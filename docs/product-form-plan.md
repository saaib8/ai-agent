# Product form: Sara's questions asked together

Status: built 2026-12-14 (prompt agents/v2.129), branch feat/product-form; the store widget and the gateway still to follow.

## The problem

When a shopper names a kind ("show me sofas"), Sara asks two or three questions
before showing anything, one per reply (CLAUDE.md 10.2):

```text
"show me sofas"      -> Sara: "Which colours do you like?"   [Beige] [Grey] ...
"Beige"              -> Sara: "Any style in mind?"           [Modern] [Classic] ...
"Modern"             -> Sara: "How many should it seat?"     [2] [3] [4] ...
"3"                  -> products
```

Each answer is a full turn: a routing call, then Sara's calls (about 3 model
calls a turn). The shopper waits three times before seeing a product.

## What changes for the shopper

```text
"show me sofas"      -> Sara: one line + one form (colour, style, seats)
one tap on the form  -> products
```

1. **One form, when two or more questions are open** - with no limit on how
   many since 2026-12-15 (it was three): every question Sara chooses that the
   store's data can fill. Before that: The
   budget is always on it while it is unknown. Sara chooses the rest, the most
   important for the kind (seats for a sofa, size for a rug, style for a lamp):
   three in total, the budget included - the budget and Sara's two, or three of
   hers once the budget is known. When two or more are still
   open, they come as one form under her one-line reply.
2. **What did not fit is asked later, in chat.** Questions left off the form
   are Sara's follow-ups once products are on screen - at most one a turn, as
   today (10.2) - each narrowing what is shown.
3. **One open question stays a chat question.** "A beige modern sofa" leaves
   only the seats: Sara asks that in chat with chips, as today. Nothing open
   ("a 3-seater beige modern sofa") shows products at once, as today.
4. **A vague kind is still asked first.** "A table" gets one chat question -
   which kind of table - and the form (or single question) follows once the
   kind is clear.
5. **Each question: the store's options, several may be picked (one for the
   type, since a search is for one kind), plus a box to type** - except size, which has only its number boxes. Options come only from
   what the store stocks for that kind. Each box's placeholder says what to type,
   plainly: "Or describe the colour you want", "Or tell me the seats you want",
   "Or describe the style you want", "Or tell me the kind you want" (in the
   reply's language). The material's box asks for their use instead - "Or tell
   me how you'll use it, and I'll help you choose" - since most shoppers do not
   know materials: Sara reads it ("kids at home, we eat there daily") into the
   search's wording and `materials_to_avoid` (glass for small children), as she
   does with what they tell her in chat.
6a. **Size and material off the form** (2026-12-16): Sara can no longer
   put them on it (`CHOSEN_QUESTIONS`); asked, if they matter, as a
   follow-up once products are shown - a floor lamp's floor size meant
   nothing to a shopper. Their builders stay, to bring back in one line.
6. **A sofa's type** (added 2026-12-15; Sara's choice since 2026-12-29; four
   types, one pick, 2026-12-31): a sofa form asks it when Sara chooses it, in
   her order and in place of the type - Straight sofa (`sofa`), Sectional sofa
   (`sectional-sofa`), Single seater sofa (`single-seater-sofa`) or Chaise
   lounge (`chaise-lounge`), each only where the store stocks it, the question
   only when two or more are - with fewer, the kinds question as before; never a
   sofa set (`seating_v1.yaml` `shapes`). Once seats are decided ("a 3-seater")
   only the types that seat several are offered.
   The question is titled Type (النوع); the last three are named as the
   vocabulary names them (كنبة زاوية, كنبة فردية, شيزلونج), so the form and the
   cards agree. One picked searches that type alone; none is any sofa. Seats
   ticked beside a single seater (it seats one) or a chaise lounge (never
   counted in seats) do not apply: it is searched with no seats
   (`seats_do_not_apply`). Neither type records seat counts in the catalog, and
   needs none. Never curved, round or another shape the data does not hold.
6b. **Anything else** (added 2026-12-15): after the questions, one optional box
   - "Anything else you'd like me to keep in mind? (Optional)", placeholder
   "Tell me about your space or anything you love" (Arabic alike). Not one of
   the questions. Its words reach Sara as `anything_else_in_their_words`,
   read like any message: what fits a field goes there, a feel or use in the
   search's wording, their home or life kept with `note_about_them`.
7. **One button, worded for the kind** ("Show me sofas"). Nothing is required:
   sent empty, it is "just show me".
8. **Typing always works.** A shopper who ignores the form and types "grey, 3
   seats" gets the same result; the form is a shortcut, never a gate.

### What a question can be about

The budget, and what the store's data holds for the kind, as today: colour,
style, main material, seats, size, and the exact kind (a corner sofa or a
straight one). Never a shape, theme or feature the data does not hold.

The budget on the form replaces "never the budget as an opener" (CLAUDE.md
10.2): it sits beside the other questions and may be left blank. A budget given
is a limit, as a typed one is (13.1).

| Question | Options | Picks |
|---|---|---|
| Budget | one "Up to" box in the store's currency, the real price range of what a search for the kind shows said above it - the kind's own and the kinds shown beside it (a sofa's, a sectional's and a sofa set's), narrowed to what they decided (a 3-seater's); left off when the kind already has a budget, given now or earlier in this chat (never from an earlier chat) | one amount, passed on as typed |
| Colour | the kind's stocked colours (`this_store_has.colours`, narrowed to what they decided) | several |
| Style | its stocked styles | several |
| Material | its stocked main materials | several |
| Seats | its stocked seat counts, every one, with those of the kinds shown beside it | several |
| Size | two number boxes, from and to, within the store's range for the kind (below) | one range |
| Kind | the stocked kinds that compare with it (`compare_groups_v1.yaml`: a corner sofa beside a sofa) | one |

**Size, one rule for every kind.** The same number boxes as the room form's
size (`RoomFormDimensions`: two boxes with up and down), here labelled From and
To in cm, each limited to the store's smallest and largest size for the kind,
with the range said above them ("This store's sofas run from 150 to 320 cm
wide"). The side shown is the floor side (15.1) whose sizes vary most among the
kind's stocked products - a sofa's longer side, a bed's shorter one - worked out
from the store's data, so no bed or rug rule lives in code. No small / medium /
large, no size names in code. No typing box under the size: a shopper who thinks
in names ("king") says it in chat, and Sara reads it as she does today. The shelf has no sizes today:
the catalog overview gains each kind's smallest and largest on both floor sides.

## How it works

### Who decides what

- **Sara decides when and which questions.** A new tool, `ask_product_form`
  (Sara's alone): the kind (as `ask_about` takes it) and the questions she
  chose, two or three, from the closed list above. She does not word them or
  write options.
- **Code builds the form** (`app/services/product_form.py`): each question's
  label in the reply's language, its options from the store's shelf for that
  kind, narrowed to what they already decided (the same narrowing
  `ask_about` does, `app/agents/decided_stock.py`), the box's placeholder and
  the button's words. A question with fewer than two stocked options is left
  off; if fewer than two questions are left, the tool says so and Sara asks
  the one left in chat, or searches.
- `ask_about` stays: Sara uses it to learn what the store carries before
  choosing the questions, exactly as today.

### The answers

- **One tap for the whole form**: a new top-level `product_form_action` on the
  chat request (beside `room_form_action`): the form's number, each question's
  picked keys, and each question's typed words.
- **Picked keys are read back through the form the session remembers**
  (`AgentStateV1.product_form`), like the room form: a client can name an
  option, never invent one. A stale form number is refused.
- **Straight to Sara, no routing step.** The tap names `ask_product_form`, which
  has one owner, so the turn starts with Sara (CLAUDE.md 17.3), as the room
  form starts with Nora.
- **Sara reads every answer and searches.** Picks and typed words reach her as
  the shopper's answers; she builds `search_products` from them as she does
  from chat answers today. Nothing is searched by code from the tap - one path,
  so typed and tapped answers are read together ("3 seats" plus "low, for the
  majlis").
- How picks search, as today's rules already say:
  - colour, style, material: preferences (`colours_wanted` ...); several are
    alternatives; they order, never hide;
  - seats: a filter, one range from the lowest to the highest picked (2 and 4
    lets 3 in);
  - size: only the boxes they moved (from, up to, or both), approximate - widened when
    too few match, and the closest shown when none do (13.5); a box left as it was is no bound;
  - kind: the kinds searched.

### Cost

A form turn is a normal Sara turn (routing + Sara). The tap costs Sara's calls
only - no routing call. Two or three question turns become one form turn and
one tap.

## What the screen shows

- A new `presentation.product_form`: its number, the questions (kind, label,
  options as key + label, several allowed, the box's placeholder), and the
  button's words. Same shape as the room form's, so the console's form card is
  reused.
- **The store widget has to draw it**: added to
  docs/widget-display-contract.md, words in `labels`. A widget that ignores the
  field still works: the reply asks the questions in one message and typed
  answers are read as today.
- **The backend gateway passes `product_form_action` through**, as it does
  `room_form_action`. Ship the agent side first (agent-deploy-targets).

## Sara's instructions

- Replace "two or three of its questions, one a reply" with: after
  `ask_about`, choose the questions still open; two or more -> `ask_product_form`
  and one short line beside it with no question of its own; one -> ask it in
  chat with chips; none -> search.
- When the form's answers arrive: search with everything said, show products,
  ask nothing the form asked.
- Everything else of 10.2 stays: never budget first, chips only from stock,
  "just show me" shows at once, at most one follow-up once products are shown.

## Tests

- Unit: the form built per kind and what is decided; options only from the
  shelf, narrowed; a question with under two options left off; the size range and
  the side that varies most; answers read back (a key the form did not offer refused, a
  stale number refused); typed words kept per question.
- Tool rules: `ask_product_form` is Sara's alone; its tap routes to her with no
  supervisor call; fewer than two questions -> `too_few_questions`.
- Conversation evals: "show me sofas" -> form; "a beige modern sofa" -> one chat
  question; "a 3-seater beige modern sofa" -> products; form answered with picks
  only, with typed words only, empty; Arabic.
- Live check on stage: turns and seconds from "show me sofas" to products,
  before and after.

## Out of scope

- The room form and Nora's questions.
- Questions after products are on screen (still at most one in chat).
