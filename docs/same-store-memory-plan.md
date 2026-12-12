# Same-store memory and in-chat signals (phase 1)

Status: steps 1 and 2 committed; **step 3 built** (`feat/chat-signals`, uncommitted); step 4 to come. Phase 1 ships as one pull request.

Phase 1 of the shopper-profile work (checklist sections 9 and 10). A shopper who
comes back to the same store in a new chat is remembered, and within a chat the
agent notes how they feel about what it shows. Phase 2 (durable events in the
backend) and phase 3 (across stores, signed-in only) come later and build on
this.

Phase 1 is a trial: it proves the memory works across chats and sets up where
it is collected. It is kept in Redis exactly as long as the cart is; keeping it
for good is phase 2.

## What a customer gets

**Remembered in a new chat** (same store):

- "Hi again - still looking for the living room? Last time you liked beige and
  wanted nothing grey." Their taste leans the new chat's searches from the
  first one.
- "Your living room was 4 x 5 m with a 15,000 budget - still the same?" A room
  they described is not asked again; a budget is confirmed before it is used.
- "The bedroom I designed for you last week" can be talked about: its pieces
  are remembered.
- "Do you still have the two cats?" is not needed: what they told us about
  their home is kept as a short note, and guides what the agent suggests.
- "What do you remember about me?" lists it all; "forget that" or "forget
  everything" removes it.

**Noticed within a chat:**

- "That's a bit pricey" -> later suggestions stay cheaper, and Salman holds
  back dearer add-ons.
- "The fabric looks cheap" -> similar pieces go down the list, and the reply
  says why the next ones are different.
- "Hmm, not sure" -> the agent narrows to two and explains the difference,
  instead of asking another question.
- "I need it by Friday" -> Faysal answers from the store's delivery terms,
  never a promised date.
- Five "not this one"s in a row, or the same two compared again -> the agent
  steps back and asks one question to understand, or offers the store's team.
- "Can I talk to someone?" -> the store's team at once (works today); going in
  circles -> offered without being asked (new).

## Part A: the shopper's memory in this store

### What is kept

One record per shopper per store, beside the cart:
`zory:store:{store_id}:shopper:{shopper}:memory`.

| Kept | From | Used how |
|---|---|---|
| Taste: colours, styles and **materials** they like or avoid | `remember_taste` | leans every search in a new chat |
| Sizes per kind | `measurements_by_type` | brought back for that kind, as today |
| Rooms, each with its own size, walls, budget, palette, styles, purpose and head count | `room_project`, `note_room` | in the brief as "from before"; size used, budget confirmed first |
| Rooms they designed and finished, with their pieces | `finished_rooms`, the room package | "the bedroom you designed" |
| Notes about them (Part B) | new tool | in the brief, guides suggestions |
| First name, if they told us | new tool | greeting only |

Cart, likes, turned down and seen already travel (`ShopperCart`) and stay as
they are.

### Rules

- **Only what they said or did.** Nothing the agent guessed: a room's palette
  is kept as Nora's design for that room, never as their taste.
- **Several rooms, not one.** Rooms are a list named by their own words for
  each ("the master bedroom", "the kids' room"), else by its kind ("bedroom"),
  at most 6 - two rooms of one kind stay two. A room said again updates only
  what they said again; a finished room designed again is no longer finished.
- **The room from before never overrides this chat.** `use_room_from_before`
  fills only what this chat has not said (a size, a wall, the head count, the
  purpose), keeps their name for the room, and takes nothing from another room
  on record.
- **Newest wins, field by field.** Liking beige and later avoiding it keeps
  the avoid. Taste is general; a room's colours stay that room's.
- **Changes travel, not whole states.** After each committed turn, what that
  turn changed (before vs after) is written into the record. So an old chat
  reopened later cannot put back a taste the shopper has since changed.
- **A new chat starts with it.** On a new conversation (revision 0) their
  taste and sizes are put into the chat's state, so searches lean on them from
  the first message, and the record is kept on the chat as `from_before`, shown
  to every agent as `known_from_before`. A remembered room becomes the chat's
  room only when they say it is the same room - `use_room_from_before` copies
  its size, walls, head count, purpose and what they own, and its budget only
  when they confirmed it. A resumed chat keeps the record it started with.
- **Language is not carried.** Their first message already decides it (Arabic
  letters answer in Arabic), and a remembered Arabic would answer an English
  first message in Arabic, since Arabic is sticky.
- **Bounded.** Rooms 6, finished designs 5 (30 products each), notes 10 of 120
  characters. The record never grows with use.
- **Lifetime.** The cart's: `session.shopper_cart_ttl_s` (7 days), renewed on
  every turn; 0 switches both off. No new setting.
- **Never fails a turn.** A record that cannot be read or written leaves the
  chat as it is today, logged.
- **Signing in keeps it** (known issue 43, fixed 2026-12-10). When a guest
  signs in (`conversation_adoption`), their memory joins the account's
  (`merged_memory`), thing by thing:
  - Each colour, style, material, size kind, room, note and the first name
    keeps when it was said (`ShopperMemory.said_at`, stamped by `applied`),
    and so does each one taken back (kept for the newest `MAX_TAKEN_BACK`).
    The newer word wins - a like, an avoid or a take-back alike; a tie goes to
    the guest; a thing with no time (kept before times) counts as the older.
  - Each side's "forget everything" has a time (`forgotten_at`). What the
    other side said before it stays out: an account forget in another chat
    after the guest's words drops them, and a guest's forget drops what the
    account said before it - the account forgets too (its forgets count goes
    up, so its other chats forget their copies), and the forget waits to be
    told to their cross-store copy (`forget_to_share`). When the guest forgot
    last, what the account passed on and was shown goes too (`merged_cart`
    `guest_forgot_last`).
  - The moved chat joins it on its next load (`joined_chat`, found by
    `signed_in_guest`): the account's taste, sizes, notes and name come into
    the chat, the newer word winning against what the chat said (timed from
    the guest's record), what the chat said before an account forget leaves
    it - its messages too, from what the agents read - and its raw words and
    the room being worked on stay as they are. What
    the account brought shows as `from_before`, and the next reply - whoever
    writes it - welcomes them back in one line, once
    (`known_from_before.just_signed_in`, cleared when a chat reply is saved).
  It is kept for the account the way the cart is (`ConversationMoves.keep_cart`).
- **Forgetting.** "Forget that" on a taste value is `remember_taste forget`.
  "Forget everything about me" is `forget_me`, which every agent has (Faysal
  too): the record is deleted when the turn is saved, and this chat's taste,
  sizes, record and what they passed on or were shown go with it; their cart
  and liked items stay, and the reply says so. The record keeps a count of
  forgets, and every open chat forgets its own copy when it next loads; a
  forget whose write failed is finished on the chat's next save, and a chat a
  guest brings in at sign-in counts from the account's forgets, wiping only
  what came before a forget it had not heard of. Notes join it in step 2.
  The chat's messages from before the forget go too, from what the agents
  read: otherwise an agent reading "I love grey" in the history learnt it
  again and saved it back, here and to their cross-store copy (found in the
  sign-in test, 2026-12-10). Each saved message keeps when it was saved
  (`ConversationMessage.at`) and the summary when its oldest message was said
  (`ConversationContext.summary_from`); the chat that asked keeps only the
  exchange that asked, and any other chat - open elsewhere, in another store's
  forget reaching this one, or brought in at sign-in - drops what was said
  before the forget as it next loads (`said_since`), the summary with it unless
  all it holds came after. A message or summary saved before times were kept
  counts as said before. The shopper's own screen still shows the whole chat.
- **Just for this one.** "For this one, ignore my usual taste" forgets nothing:
  `search_products` `without_their_taste` sets their taste aside for that
  search and its pages, and it stays saved.

### Material taste

`remember_taste` gains `materials` and `avoid_materials` (approved values from
the vocabulary). Liked materials lean like `materials_wanted`; avoided ones
are pushed down like avoided colours. Nothing is hidden (12.4).

## Part B: notes about them

The fixed list cannot hold everything a shopper expects us to remember. Notes
take the rest, in short sentences, under fixed topics:

| Topic | Example |
|---|---|
| household | "two cats that scratch", "three small kids" |
| home | "rented flat, no drilling", "small lift, 3rd floor" |
| practical | "hates assembling furniture", "elderly mother, needs higher seats" |
| likes | "loves natural light", "no busy patterns" |
| delivery | "Riyadh" |

- **Tool:** `note_about_them` (every agent, Faysal too - the delivery city is
  his), beside the reply like `remember_taste` - no extra model call.
  Arguments: up to three notes (topic, words of 120 characters, no figures -
  "third floor", not "3rd"), `forget` by place, `first_name`,
  `forget_first_name`. Notes are the shopper's (`CustomerPreferenceState`),
  carried into a new chat like their taste, written back as changes, merged on
  sign-in (the newer name and note wins), and wiped by `forget_me`.
- **Only from their own words**, about their home and shopping. Never health
  details beyond what furniture needs, religion, money troubles, or anything
  about other people beyond "elderly mother" / "small kids".
- **Guide, never filter.** A note changes what the agent chooses and says, and
  nothing in code reads it.
- **Turned into search choices by the agent**, said to the customer:
  - cats -> a new search argument `materials_to_avoid` (this search only)
    pushes velvet and silk down;
  - kids -> glass down;
  - rented -> floor lamps, not wall lights.
- **Never a claim the data cannot back.** "Not listed as scratch-resistant",
  never "pet-proof" (the household suite found none today; it stays checked).
- **First name:** its own field, from their words only ("I'm Huda"), used to
  greet them. In phase 3 it comes from their account instead.

### The cat lamps fix

Today the shopper's whole message ranks the search (`customer_words`, 16.1), so
"I have two cats. Show me table lamps" ranked cat-shaped lamps first in 5 of 5
runs. Fix: their message is left out of the ranking when the agent says it was
about their home (`search_products` `rank_by_their_words` false), or when a note
was made of it earlier in the turn. Every other search is unchanged ("beige
king beds" still ranks by their words).

## Part C: signals within a chat

Every signal is **saved as an event, reacted to in this chat, and kept for phase 2** -
nothing carries into the next chat. A mood belongs to its moment ("hesitating" last
week says nothing about today), and the room budgets of step 1 already carry what
they want to spend; a lasting "price-sensitive" trait is phase 2's to work out from
many events.

### Noted by the agent (what they say)

Tool `note_signal` (every agent), beside the reply; only from their words, never a
guess from tone. Kinds and what the agents then do:

| Kind | Example | What the agents do |
|---|---|---|
| `price_too_high` (a product, or prices in general) | "that's pricey" | cheaper next; no dearer add-ons; a real saving mentioned if there is one |
| `product_objection` (a product, and what) | "looks cheap" | what they disliked goes lower; say how the next ones differ |
| `unsure_of_style` | "I don't know what I like" | Nora's direction, or "you decide" |
| `size_worry` | "will it fit?" | ask the room's size, `measure_fit` |
| `hesitating` | "hmm, not sure" | narrow to two, explain the difference, offer to compare; never pressure |
| `in_a_hurry` (by when, in words) | "by Friday" | Faysal's delivery terms; never a promised date |
| `wants_a_person` | "can someone call me?" | Faysal `contact_store` at once |

### Counted by code (what they do)

As each turn is saved (`app/services/chat_signals.py`), with limits in
`session.signals`: products turned down in a row, lists shown with nothing liked or
added, the same products compared again. Anything liked or added starts the counts
over. Past a limit the chat is going in circles: the moment is kept as a counted
signal for phase 2's analytics, **silently** - no agent is told, and nothing the
agents say or show changes (decided 2026-12-01).

Known gap: a comparison opened from the compare bar (a read-only screen) is not
counted toward "compared again" - only the agents' comparisons are.

### Kept for phase 2

Each new signal is an event (kind, said or counted, product, for a product they
disliked a fixed word of what - look, fabric, size, quality, colour, comfort, other -
and time; never their own words) kept with the shopper's memory (`ShopperMemory.events`, the newest 50, as long as the
cart) and one `chat_signal` log line. A later chat never reads them; forgetting
everything takes them too. Phase 2 moves them to permanent storage for analytics
and the long-term profile.

## Deploying phase 1

Phase 1 ships as one change, and every chat it saves carries fields today's code
does not know (`extra="forbid"`): after its first list a chat holds `streaks`, and a
shopper's chat may hold `from_before`, `signals` or their notes. Rolled back, those
chats would be refused until they expire (a day). **If phase 1 is ever rolled back,
clear the chat sessions** (`zory:store:*:session:*`) so shoppers start a fresh chat
instead of an error; their carts and memory records are separate keys and can stay.

## Checklist coverage after phase 1

- **Section 9**: 12 of 17 rows, within one store. Still open:
  - previously purchased;
  - recurring behaviour;
  - long-term profile;
  - brand and collection (on hold).
- **Section 10**: noticed and acted on within the chat:
  - purchase urgency;
  - budget sensitivity;
  - price and product objections;
  - size and fit;
  - style uncertainty;
  - comparing;
  - hesitation;
  - needs a person.

  Still open, needing phase 2:
  - abandoned cart and high intent (they need the store's checkout events);
  - when to follow up and how (there is no way to reach the shopper yet);
  - next best offer (upselling is on hold).

## Build order

Each step ends with its tests, the full gate, and a QA review.

1. **Record and new-chat start:**
   - the memory record, its reducer from a turn's changes, the save beside the
     cart and the load into a new chat;
   - `known_from_before` in the brief;
   - adoption and moves;
   - material taste.
2. **Notes:**
   - `note_about_them` and the first name;
   - `materials_to_avoid`;
   - the cat lamps fix;
   - instructions.
3. **Signals:**
   - `note_signal`, and the counters - going in circles counted silently;
   - instructions per kind;
   - each signal kept as an event with the memory, for phase 2.
4. **Live check** (`evals/memory/`, the household suite moved in from my
   scratchpad):
   - same message, said earlier, a **new chat** after telling us, and the
     control;
   - a signals suite (pricey, hesitating, five turn-downs, wants a person);
   - repeated runs, scored before and after.

Prompt version: one bump per step that changes instructions.

## Decisions

1. **How long (decided):** as long as the cart, `session.shopper_cart_ttl_s`
   (7 days). Phase 1 is for trying it across chats; phase 2 keeps it for good.
2. **Who (recommended):** every shopper the platform names, as the cart does today. Limiting
   it to signed-in shoppers needs a new field from the backend
   (`ChatRequest` cannot tell today); proposed with phase 3.
3. **Notes in phase 1 (recommended):** yes. The household test showed the facts are used
   when they are in the message and lost when they are not.

## Not in phase 1

- Across stores, and the backend's event table (phases 2 and 3).
- A screen where the shopper sees and edits their memory (the widget's work).
  Phase 1 answers "what do you remember?" in the chat.
- A summary of the last chat's words: the facts carry, not the conversation.
- Delivery dates, follow-up messages, abandoned-cart reminders.
