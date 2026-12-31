# Known Issues

Issues reported from using the application, with the cause found in the code
and the proposed fix. Status is **Open** until a fix is made and verified.


## Agreed direction (2026-09-24)

The fixes below make the app a better assistant, but on their own they add
**scripted rescue paths** for situations predicted in advance. A situation
nobody predicted, such as "a sofa that fits through an 80 cm door", would
still hit a dead end. Adding each fix as another special case in
`turn_coordinator.py` would also keep growing the code that is already too
large.

What makes the agent smart is the **"look and decide" loop** (issue 1): the AI
sees the result of each step and chooses its next move from a toolbox of safe,
store-locked tools. That is how it handles **unknown paths that appear
later**.

**Agreed order of work:**

1. **Quick wins in the current system.** These are needed either way:
   - the 502 recovery ladder (issue 6);
   - colour mapping (issues 2 and 5);
   - typed "show more options" (issue 7);
   - writer tone (issue 10).
2. **Conversation test suite.** Define "smart" as real scripted conversations
   (8-seat sofa, dark gray, "only the sofa", etc.) before building the loop.
3. **Agent loop with tools** (issue 1), reusing the existing search pipeline,
   bundle optimiser, designer and catalog capability service.
4. **Remaining fixes as tools, not scripted paths:**

   | Fix | Tool |
   |---|---|
   | Seating bundles (issue 4) | `build_combination` |
   | Dead-end recovery (issue 9) | the loop itself |
   | Category suggestions (F2) | `catalog_overview` |
   | Household size (issue 8) | asked when it matters |
   | Memory (issue 3) | `update_preferences` |
   | Room checklist (F3) | a step in the room flow |


## Plan review (2026-09-24)

The agreed direction covers every reported issue. Checking it against
everything found in the code review left the gaps and decisions below; they
are folded into the revised order at the end of this section.

**Verified:**
- **Pinecone text ranking works today** (confirmed by the user). The index
  holds text embeddings, so semantic wording ("cozy", "lighter") is ranked
  correctly. The preference-based fixes can rely on it.

**Decision - missing seat counts (confirmed by the user):** skip the seat-count
filter where the data is not present. Seat-count coverage in store 50:

| Coverage | Types | Seat-count handling |
|---|---|---|
| Well covered | sofa (166/173), sofa-set (31/31), sectional-sofa (13/15), sofa-bed (9/10) | Filter on it |
| Implied one-seaters (issue 4 decision) | chair types, stool, single-seater-sofa | Treated as 1 seat |
| Mostly missing | dining-table (1/4), chaise-lounge (1/2) | No filter; the requirement is used for ranking and mentioned in the reply |

Rules:
- A product with an unknown seat count is **not hidden**. It is shown after
  the products that confirm the seat count, and its card says the seat count is
  not listed.
- It is **never described as meeting the requirement**, and never counted in a
  seating-bundle total (issue 4).
- Designer plans ("a dining table for 6") follow the same rule, so a room is no
  longer left without a table because seat counts were never recorded.
- Rule change needed in CLAUDE.md 13.5, which currently says a NULL capacity
  must never be released.

**Decision - colour and style: soft by default (agreed 2026-09-24):**
Colour and style are handled by ranking, not filtering, except when the
customer explicitly rules alternatives out. This replaces the fixes in issues
2 and 5.

| Situation | Behaviour |
|---|---|
| Ordinary wish ("beige", "dark gray", "cozy", "Modern") | **No filter.** Products whose `main_color` / `styles` match the approved values the wish maps to come first (a deterministic code rule), then Pinecone similarity. Nothing is hidden. |
| Wish + explicit sort ("cheapest beige") | **Matching products first, by price**, then the rest by price. Without this, the price sort would show the cheapest sofa of *any* colour first. |
| Strict ("only black", "must be Japandi", "no other colours") | **Exact filter.** Reliable because `main_color` and `styles` are 100% approved values in the reviewed data. Zero results go down the recovery ladder: "No black ones, but here are our charcoal sofas." |

- The AI maps everyday words onto approved values, one-to-many
  ("dark gray" → Grey, Charcoal); code checks every value is approved.
- Pinecone alone is not enough for the "matching first" guarantee: to an
  embedding, charcoal and black are close, so a partition by the stored value
  is needed.
- CLAUDE.md 12.4 must be updated: one-to-many mapping allowed; a strict value
  outside the vocabulary goes to the recovery ladder instead of being
  unresolvable.
- **No tone tags on colours (decided by the user).** Customers describe colour
  in open-ended ways ("darker", "warm", "earthy", "soft"), so fixed tags such
  as dark/light or warm/cool would never cover them. The AI decides, per
  request, which approved colours match the customer's words. It is given:
  - the approved colour list;
  - the colours of the cards on screen, so relative words like "darker" mean
    darker than what is shown.

  Code checks that every chosen value is on the list.
- **The same colour set drives both behaviours.** For a wish ("show me darker
  sofas") it decides which products come first. For a strict request ("only
  dark ones") it becomes the PostgreSQL filter.
- **Must work for new searches and follow-ups alike.** Today only query
  understanding (new searches) has the colour list; the decision model (which
  handles follow-ups) does not. The fix must give follow-ups the same list and
  the same rules, preferably by routing follow-up colour and style changes
  through query understanding (issue 11).
- **Consistency risk:** the AI may choose slightly different sets for the same
  word on different turns. Mitigate with the conversation test suite ("darker",
  "lighter", "warm tones", "earthy", "only dark ones", as new searches and as
  follow-ups).

**Decision - when to ask before showing products (agreed 2026-09-24):**

| Situation | Behaviour |
|---|---|
| Single product search ("show me sofas") | **Ask and show in the same reply.** Products appear immediately, with one question and tap-to-answer chips: "Here are some sofas to start with. How many people usually need a seat?" [2] [3] [4] [5+]. The answer reorders or narrows the results. Never a question *instead of* products. |
| Whole room ("design my living room") | **Ask first**, on one screen: budget + household size (at most two questions, once), together with the category checklist (F3). Then build. |
| Genuinely ambiguous request ("show me a table") | Ask **one** question first, with chips of the store's real options, because guessing would show the wrong products. |
| Problem recovery ("only neon ones") | One question with chips (recovery ladder step 4). |

- Never ask for something already known (budget, household, room size on
  record).
- Never more than one question per reply, except the whole-room opening
  screen.
- Not adopted: always asking before showing for particular categories (e.g.
  seat count before any sofa is shown). This is possible later as a
  per-category rule if customer data shows it helps; the trade-off is one
  extra step before anything is on screen.

**Decisions - scope and success (agreed 2026-09-24):**
- **Language:** English only for now. Arabic is not supported in this phase.
- **Success criteria:** the work is done when every issue in this file is
  resolved (every numbered issue, every accepted gap and risk, and the planned
  features). Each one gets at least one scripted conversation in the test
  suite that fails before the fix and passes after it.
- **Catalog data** (material, `room_types`, descriptions, missing seat counts,
  other stores' commerce fields) is a known gap, worked on separately on the
  data side (G5, R3). The agent reports honestly what the data does not cover
  rather than guessing.

**Gaps not covered by the plan:**

| # | Gap | Fix |
|---|---|---|
| G1 | Plain searches ("show me sofas") show the 5 oldest products (sorted by id). The agent loop does not fix this. | A deliberate default order: a spread of prices and styles, or a popularity signal |
| G2 | "Sofas under 5000" asks which currency, although every store-50 product is SAR | Derive a store's currency from its catalog when it has exactly one clean currency; ask only otherwise |
| G3 | The "sofa 5" kind check is broken: the decision model has no category list, and "sofa" wrongly rejects a sectional sofa | Give it the taxonomy; match related types |
| G4 | Speed is not addressed, and the loop plus a better writing model make it slower | Latency target, streaming replies, a "thinking" indicator, faster models for simple steps, parallel room searches |
| G5 | Data gaps code cannot fix: no `material` column, `room_types` empty, dining-table seat counts, the recliner decision | Django / data-preparation work, tracked separately |
| G6 | "Matching colour first" is not guaranteed by Pinecone similarity alone | Code rule: products with the preferred colour first, then by similarity |
| G7 | Several fixes contradict current CLAUDE.md rules (12.4, 13.4, 13.5, 10) | Update CLAUDE.md before coding |

**Conflicts to resolve:**
- **Question budget for a whole room.** Budget + household (issue 8) + the
  category checklist (F3) must fit one screen, then no more questions.
- **"Only neon" must not be softened silently.** Recovery-ladder step 3 applies
  to preferences only; a strict request skips to step 4 (ask), or shows
  alternatives with a clear explanation.
- **Button confirmations:** F1's instant fixed confirmation is an agreed
  exception to issue 10's "every reply through the writer".
- **Tests come first.** Some current golden cases require the old behaviour
  (e.g. "sofas under 5000" → currency clarification) and must be updated with
  the fix.

**Revised order of work** (supersedes the order above):

0. **Prepare:**
   - update the CLAUDE.md rules (G7, seat-count decision);
   - write about 15 starter conversation tests.
1. **Quick wins:**
   - 502 recovery ladder;
   - colour mapping with "matching first" (G6);
   - typed "show more";
   - writer tone;
   - default product order (G1);
   - store currency (G2);
   - the decision model's category list (G3);
   - seat-count handling.
2. **Speed and timeouts (G4, R1):**
   - shorter per-call AI timeout and fewer retries (today one slow call can
     take ~3 minutes: 60 s x 3 attempts);
   - separate reasoning effort per step (fast and low for routing and query
     understanding, higher for the designer and writer);
   - an overall time limit per reply, with a friendly "that took too long, try
     again" message instead of a gateway error;
   - a request timeout in the frontend;
   - streaming replies and a "thinking" indicator;
   - parallel room searches.
3. **Full conversation test suite.**
4. **Agent loop**, with a question budget.
5. **Features as tools:** seating bundles, category suggestions, memory, room
   checklist.
6. **In parallel, data side (G5):** material, `room_types`, dining-table seat
   counts, the recliner decision.


## Open risks that can break the system (2026-09-24)

Ranked by how badly they break things. "Break" means an error screen, a
stuck conversation, a wrong answer stated as fact, or an outage, not just a
weaker reply.

| # | Risk | What breaks | Where tracked |
|---|---|---|---|
| R1 | **Turns can exceed gateway timeouts.** A reasoning call takes 9-20 s, and a search turn makes 3 in a row (decision, query understanding, writer); a room turn adds the designer. `LLM__TIMEOUT_S=60` with `MAX_RETRIES=2` means one slow call can take ~3 minutes. Any load balancer or proxy with the common 60 s limit returns a 504; the frontend `fetch` has no timeout, so the user just waits. | Error or endless spinner in production | G4, revised order step 2 |
| R2 | **502s from AI output rules.** Decision-model rule violations, rejected follow-up changes and invalid room measurements all reach the customer as errors. | Error screen, frequent | Issue 6 |
| R3 | **Every store except 50 is effectively empty.** Only 1,036 rows (all store 50) have commerce fields; the other ~76,000 are NULL. Switching to another store makes capabilities empty and every search return nothing. `price_unit` outside store 50 also contains non-currencies (Arabic nouns, numbers, "test"). | The multi-store promise, silently | G5 (data) |
| R4 | **Wrong product selected or refused.** The decision model has no category list, so the "sofa 5" kind check switches off for multi-word types, and "sofa" wrongly refuses a sectional sofa. | Wrong item recorded, or a pointless question | G3 |
| R5 | **Wrong price stated as fact.** The numeric guard only checks that a figure appears *somewhere* on screen, not on the card being talked about; the prompts also contradict each other on whether prices are visible. | "The second one is 2,450" when that is the fourth card's price | Issue 10 / G3 |
| R6 | **No rate limiting and no authentication.** Any client can send unlimited messages for any `store_id`; each message costs 3-4 reasoning calls. | OpenAI bill, capacity under abuse | New - needed before public launch |
| R7 | **Product ids change when Django edits a product.** Editing a product's category or image deletes and re-creates the row (`core/views.py` ~line 3740). Selections and room lines pointing at the old id silently disappear; the commerce fields are lost unless the pending Django fix shipped. | Customer's picks vanish mid-conversation | Data / Django |
| R8 | **Expired sessions confuse the screen.** Sessions live 1 day in Redis (`ttl_s=86400`, 1 hour before 2026-10-28). After that the backend starts fresh while the UI still shows old cards, so "the second one" resolves against nothing. If the "send expected revision" setting is on, every message returns 409 until the chat is reset, because the frontend never updates the revision after an error. | Stuck or confused conversation | New |
| R9 | **Double submissions.** Two requests on the same session (a chip tap plus Enter, or F1's extra buttons) make one fail with 409 "This conversation moved on". Controls are disabled while sending, which covers most, but not all, paths. | Occasional error | New - check with F1 |
| R10 | **Plain searches show the oldest 5 products.** Not a crash, but every first impression is effectively random. | Relevance | G1 |

**Suggested order:** R2 and R1 first (they break most often), R6 before any
public launch, R3 before onboarding a second store, then R4 and R5 (wrong
facts).

---

## 1. The assistant behaves like a search box, not a smart agent

**Status:** Open - fix direction agreed (see "Agreed direction")

**Reported:** The application does not act smart. The LLM has no real
influence on which products are shown; the application just runs the search.

**Cause:** Each turn is a one-way pipeline:
understand → search once → describe the result. The AI is used only at the
start (reading the message) and at the end (writing the reply). It never sees
the search result, so it never gets a second move to recover, suggest an
alternative or combine products. CLAUDE.md rules also forbid it from
interpreting colours or styles outside the approved list, and from switching
product type after an empty result.

**Proposed fix:** Redesign as one agent with a toolbox of safe, store-locked
tools (search, catalog overview, combinations, designer, preferences) and a
capped loop of about 4 steps: act → look at the result → decide the next move.
Rewrite the CLAUDE.md rules to allow alternatives and combinations, provided
every product shown comes from the database and every change is explained to
the customer.

Target design details:
- **Toolbox:**
  - `search_products` (hard limits plus soft wishes);
  - `catalog_overview` (store's types, counts, colours, seat and price
    ranges);
  - `get_product` / `compare_products`;
  - `build_combination`;
  - `ask_designer`;
  - `plan_room`;
  - `update_preferences`.
- **Customer profile** in the session: budget (and how firm), household size,
  liked/disliked colours, styles and materials, room and size, chosen and
  rejected items. Read every turn; the customer can clear it.
- **Final check** before every reply: every product, price and number shown
  must come from a tool result this turn.
- **Safety kept:** the store is locked by code, no database access for the AI,
  no invented products or prices.
- **Step cap** of about 4 tool calls per message; simple requests finish in
  one.
- **Traces** of every step (thought → tool → result) for debugging.
- **Short instructions** (1-2 pages) about behaviour; past incidents go into
  the test suite, not the prompt.

---

## 2. Follow-up colour requests fail ("dark gray shades of sofa")

**Status:** Done (2026-09-25).
- The decision model and query understanding both pick from the approved
  colour/style lists (a constrained schema), one-to-many.
- Matching colours come first in ranking.
- There are no errors on follow-ups.
- Live: "dark grey shades" → Charcoal/Grey first. See issue 6, stages A-D.

**Reported:** After seeing sofas, the user says "I want some dark gray shades
of sofa". The assistant does not understand it, finds nothing, and shows an
error.

**Cause:**
- The approved colour list has Light Grey, Grey and Charcoal but no "Dark
  Grey".
- Follow-ups are handled by the decision model, which is not given the colour
  list.
- CLAUDE.md 12.4 forbids mapping a word onto the nearest approved colour.
- If the decision model writes a colour not on the list, the code rejects it
  and the customer gets a 502. If it treats the colour as a soft preference
  instead, the results barely change.

The store has 16 Grey and 2 Charcoal sofas that should have been shown.

**Proposed fix:**
- Let the AI map everyday colour words onto approved values, one-to-many
  (dark gray → Grey, Charcoal), with the code still checking each value is
  approved.
- Show matching products first, then the closest others, so the screen is
  never empty.
- Never return an error for an unmapped word; reply conversationally instead.

---

## 3. Customer preferences are not carried across follow-up queries

**Status:** Partly done (verified live 2026-09-28).
- Works: a liking stated about themselves ("I love modern style", "I usually
  prefer beige") is saved as a customer preference and ranks every later
  search, across product types. "I love modern style" -> sofas -> rugs: the
  rug search ranked by Modern (`semantic_used: true`), all 5 cards Modern.
- Still open: a colour or style said inside a request ("show me beige
  sofas") belongs to that search only and is dropped when the product type
  changes. "beige sofas" -> rugs and "beige modern sofas" -> center tables
  both searched with nothing carried (`semantic_skip_reason:
  no_semantic_intent`). The rug reply even said "beside a beige sofa" while
  showing grey and mustard rugs.
- Decision needed before fixing: style should most likely carry (modern
  sofas -> modern table). Colour is less clear - beige sofas do not mean
  beige rugs, and a designer may suggest contrast - so it may carry as a soft
  lean or as the room's palette rather than the same colour.

**Reported:** Preferences the customer states are not remembered in follow-up
queries.

**Cause:** Stated likings are tied to the current search only. The rules treat
"show me Modern sofas" as that one task's criteria rather than a lasting
preference, so moving to another product (for example sofas → rugs) drops them.
There is no structured customer profile that is read and updated every turn.

**Proposed fix:** Keep a structured customer profile in the session (budget,
household size, liked and disliked colours/styles/materials, room, chosen and
rejected items). Read it every turn, update it when the customer states
something, and apply it to related searches. The customer can clear it
("forget that").

---

## 4. "Sofa for 8 or 9 people" returns "nothing in the catalog"

**Status:** Done on branch `feat/agent-catalog-awareness` (2026-09-26),
reviewing and reworking a teammate's first version.
- One-seat part (2026-09-25): chair types, stool and single-seater sofa seat
  one and are never hidden by a seat filter.
- Seating combinations: every real combination is worked out - two or three
  sofas, or sofas with armchairs - holding every piece to the customer's
  colour, style, wishes and sizes, within budget. "Beige, 8 people, under
  5000" went from one sofa bed + 5 chairs to a beige 6-seat set + loveseat
  (3,440), two 3-seaters + a loveseat (3,490), or the set + 2 sofa chairs.
- The shape is asked first (with real "from" prices, colour if unknown, never
  budget), once; the answer, "either", or ignoring it all work; "I'll take the
  second option" saves that combination to their picks.
- The reply never claims a colour, style or size a combination did not meet.
- "Show more options" with combinations on screen showed the same three again
  and called them new; now it shows the next best, never repeats, and says
  honestly when a shape has run out (offering the other one). "I don't like
  the second option" replaces just that one. Live: paging and not-this-one
  6/6, 0 repeated combinations across 6 "show more" turns.
- Only one product per kind of piece was ever used, so "9 people, dark,
  under 5000" showed 2 combinations and then "no more" although 6 exist (12
  dark 3-seaters). Now each layout comes in several real versions, paging
  looks deeper each time, and all 6 are reached before "no more". Switching
  shape ("sofas only", "armchairs instead") now works first time at any
  point (it needed a second model call before).
- Open: "only dark shades, remove option 3" in one message is still refused
  (turning a combination down is accepted only on its own) - left as is by
  the user's choice (2026-09-26).
- Checked: unit suite 4430; each rule deliberately broken and caught; live
  seating cases 27/27 (9 cases x 3) plus paging 6/6.
- Done 2026-09-26 (user decisions): extra seats stay chair, lounge-chair and
  single-seater sofa; recliner and chaise lounge stay out; a sofa bed is a
  main piece only when asked for; "a sofa for 6" is shown the sofa set that
  seats them, as the best fit; over budget, the reply offers the closest real
  total ("about 3,700 - shall I show it?") and a yes shows the combinations.
  Live 12/12 on repeat.
- Still open:
  - swapping one piece of a chosen combination (needs combinations and room
    packages unified - agent-loop step);
  - "Boucle Fabric Swivel Makeup Chair" is classified `chair`, so it can be
    an extra seat when no colour is asked - a Django data fix;
  - "armchairs" is often read as `lounge-chair` (1 product) instead of
    `chair`.

**Reported:** Asking for a sofa for eight or nine people returns "I don't have
anything like this". It should suggest sofa sets, or buying two sofas
together.

**Cause:**
- In store 50 the largest sofa seats 5, sofa sets go up to 7, and
  sectional sofas up to 4.
- The seat count is treated as a firm requirement because it was not softened.
- Firm requirements are never loosened, the product type is never switched,
  and an empty search simply returns nothing.
- Nothing looks at the empty result and tries another approach.

The designer's knowledge ("a larger piece with extra seating beside it") and
the room optimiser, which can combine products, exist but are only used for
whole-room planning.

**Proposed fix - seating bundles:** Offering a combination does not break the
"category is fixed" rule. Sofas, sofa sets, sectionals and chairs are all in
the `seating` category. The customer's seat count is met exactly, not
relaxed; it is just spread over several pieces.

| Step | Owner |
|---|---|
| Detect that no single product meets the seat count (compare the request with the largest seat count per stocked type) | Code |
| Propose 2-3 combinations of *types and seat counts*, not products (e.g. sofa set 7 + 1-2 chairs; sofa 5 + sofa 4) | Interior Design Agent, new "seating solution" task |
| Validate each plan: approved seating types, stocked by the store, seats add up to the target (the sum is computed by code, never trusted from the AI) | Code |
| Find real products for each piece and pick a matching, in-budget combination with real prices and a real total | Code: existing search pipeline + bundle optimiser |
| Present 2-3 bundle options; the customer picks one, then can swap pieces with the existing room controls | Writer + existing bundle cards |

**Decision (confirmed by the user, 2026-09-24):** every chair type and the
single-seater sofa seat exactly one person:

- `chair`
- `dining-chair`
- `lounge-chair`
- `office-chair`
- `outdoor-chair`
- `stool`
- `single-seater-sofa`

In store 50, all 96 single-seater sofas and all chairs have an empty
`seating_capacity`. The implied capacity must be recorded as reviewed domain
data in the taxonomy registry, not guessed in code or by the AI.

Not included, pending confirmation: `recliner` (some recliners seat 2-3).

**Rule change needed in CLAUDE.md:** allow offering same-category combinations
that together meet a seating requirement exactly, with every product from the
catalog, the seat total computed by code, and the reply saying it is a
combination.

**Longer term:** in the agent redesign this becomes the `build_combination`
tool.

---

## 5. "Cozy lighter shade sofa" becomes a hard database filter

**Status:** Done (2026-09-25).
- Wishes are preferences by default, and only "only"/"must" filters.
- A strict colour nothing matches is lifted as a disclosed last resort.
- The writer is told how many cards match the wish.
- Live: "something cozy in a lighter shade" shows lighter sofas first,
  unfiltered. Rules recorded in CLAUDE.md 12.4 and 13.5.

**Reported:** Descriptive wishes such as "cozy lighter shade sofa" should
reorder results through Pinecone, not become a hard PostgreSQL filter.

**Cause:**
- As a *new* search this works as designed: the Translator (query
  understanding) treats a wanted colour as a preference, and "cozy" goes to
  Pinecone.
- As a *follow-up*, the decision model handles it. Its instructions never
  explain preference vs requirement, give only the strict example "only
  beige", and include no colour list.
- So it often marks the colour as a requirement. It then either picks an
  approved value like "Light Grey", which becomes a PostgreSQL filter, or
  writes a value not on the list, which gives a 502.

Pinecone text ranking is confirmed working (see "Plan review"), so once the
colour stays a preference, "cozy lighter shade" is ranked correctly.

**Proposed fix:**
- Follow-up colours and styles become preferences by default. They become
  filters only with explicit words such as "only" or "must".
- An unapproved value becomes a preference instead of an error.
- Longer term, route follow-ups through query understanding, which already has
  the right rules and the colour list.

---

## 6. Frequent 502 errors

**Status:** Done (2026-09-25). Unusable model output no longer reaches the
customer as an error. Verified by reproducing all 25 original error cases, by
the independent verifier, and in live runs (0 error responses from our own
logic). The two remaining error sources are not model-output errors and are
tracked separately:
- outages (e.g. a staging-database timeout) still show an error card, under
  "friendly error for outages";
- timeouts, under R1.

History - step 1 (safety net and rule logging) is done and was
verified on 2026-09-24:

- Unusable model output now ends as a friendly, fixed "didn't catch that"
  reply. No model call is made, the customer's state is unchanged, and the
  conversation continues. This covers typed turns and button actions.
- The log records which rule failed (`llm_response_schema_violation`,
  `customer_turn_not_understood`), without customer text.
- Also fixed: the 500s from unreadable figures ("NaN", "sNaN", "1e999999",
  "1e-999999", zero or negative room sizes, inverted budgets). One shared
  reader, `app/core/numbers.py`, now handles every figure taken from model
  output.
- **Stage A done:** format clean-up.
  - Colour and style names are matched regardless of case, spacing, "_"
    and "-" (`CatalogAttributes.canonical`).
  - Money accepts "5,000", "5k" and "12.5K".
  - Percentages accept "20%".
  - Ambiguous figures are refused rather than guessed: "2,5", "0,500",
    "1,500 m" (as a length), and "5.000" as a price.
- **Stage B done:** the decision model gets the approved colour/style lists
  and its response schema only admits those values (`build_constrained_decision`,
  converted back with `to_plain_decision`).
  - It maps words to a *set* of values ("dark grey" → Grey, Charcoal).
  - A wish is a preference by default; only "only"/"must" makes a filter.
  - Query understanding follows the same rules.
  - A strict colour or style nothing in the list expresses now asks the
    customer (unresolved strict requirement).
- **Stage C done:** corrective retries before any fallback.
  - A rejected decision is re-asked once, with our own rule text.
  - A valid but unappliable decision is re-decided once, and the turn re-runs
    from the untouched state.
  - Query understanding is re-asked once, including a mismatched
    category/subcategory pair, which was previously a 422.
  - The model may ask the customer one question when genuinely unclear.
  - Limits and safeguards: at most 3 decision calls per turn; nothing is
    applied twice; screen actions and outages are never retried.
  - "Didn't catch that" is the last resort, and always leaves the state
    unchanged.
- Verified by an independent agent after every stage (real route, graph,
  runtime and services; only the providers faked).
- **Stage D done:**
  - **Strict colour/style with zero matches:** after every permitted widening,
    the colour/style filter is lifted as a last resort.
    - Every other constraint is kept (type, budget, size).
    - The requested colours become ranking preferences, so Pinecone puts the
      closest first.
    - It is recorded as a `color`/`style` relaxation, and the writer says
      plainly that none matched.
    - A strict requirement with even one match is never lifted.
  - **Preferences rank matching products first:** stored colour/style match →
    Pinecone similarity. This also applies with an explicit sort ("cheapest
    beige" = beige ones by price first, then the rest).
- **Verified:**
  - All 25 original error cases (A1-A12, B1-B4, C1-C2, plus the 500s and the
    QU 422) were reproduced on the original code and return a normal reply
    on the current code.
  - Live OpenAI run, 21 conversations: before 16/21 passed with 2 error
    responses; after 20/21 with 0 errors. The one failure is issue 7, which
    is not fixed yet.
  - Reports: `evals/conversations/last_report.txt`.
- **Follow-up fixes (2026-09-25):**
  - **Writer:** positions in the customer's current message refer to the
    previous screen. This fixed a live false statement ("none is 20%
    cheaper"); now 4/4 correct.
  - **A strict colour/style no approved value expresses** ("only red") no
    longer asks a question: it runs the stage-D last resort
    (`ResolvedSearch.unmatched_strict`, `_search_unmatchable`). Live: "only
    red" 4/4, "only purple" 4/4.
  - **Mixed strict requests:**
    - "red or beige": beige filters, red is a preference, and no false "no
      match";
    - "Modern and cottagecore": Modern filters, and cottagecore is reported
      as unmatched, because styles are all-of.
  - **A criteria change starts fresh results** (exclusions reset), so "show
    more" → "under 3000" no longer returns nothing.
    - Trade-off: a card the customer turned down ("not this one") can
      reappear after a later change.
    - Keeping explicit rejections separately is possible later.
  - **Known limit:** the "no exact match" disclosure appears on the first
    page only, not on "show more" pages after it.
  - **Writer honesty for wished colours:** the writer now gets
    `wished_colour_matches` / `wished_style_matches`, counts of cards on
    screen in a colour or style the customer asked or wished for.
    - Before: "make them red ones instead" beside black, gold and white tables
      was described as red being "the deciding factor".
    - Now: "I don't have any red coffee tables to show you here..." (3/3
      live).
  - **Live check (2026-09-25), 28 cases:**
    - 56/56 on the run before the writer fix;
    - 26/28 on the regression run after it. The 2 failures were a transient
      staging-database timeout (503), and both passed on re-run.
  - Reminder from that run: a database blip still shows the customer an error
    card, which is the "friendly error for outages" item below.
  - **Saved-session check (2026-09-25, live, reading Redis after every turn):**
    - A refined search keeps budget + strictness, seats, width + "approximate",
      colour/style wishes and descriptive words across price changes, a
      sort, and "show more".
    - A changed request resets paging exclusions.
    - A room request saves the budget, household size, room type, style and
      measurements ("4 by 5 metres" → 400 × 500 cm).
    - A selection is saved and survives new searches.
    - "I usually like warm beige" is saved to the profile (Beige, Sand, Taupe)
      and seeds later searches, e.g. rugs.
    - A strict colour stays with its own search, and is not forced onto a new
      product type.
    - **Gap found and fixed:** a measurement dropped on a type change (e.g.
      sofa width → sofa sets, which have no single footprint) was never
      mentioned. The writer received `dropped_roles` but its prompt never used
      it. Now disclosed.
    - Still open: wishes stated only inside a search ("beige sofas") do not
      carry to a new product type - issue 3.
  - **Dropped-measurement wording** (user disagreed with the first version):
    no longer blames the catalogue; it offers help instead ("these come in
    quite different shapes, so I've shown a range rather than holding to one
    width - tell me the space you have..."). Used for any type a measurement
    cannot be applied to (sofa sets, sectionals, beds, chairs). Live 3/3.
  - **Dimension changes parked (2026-09-25, user decision).** A "longer side /
    shorter side" rule was trialled for sectionals and evaluated for all types,
    then undone: size filtering stays exactly as committed. Findings kept for
    later: most furniture stores the longer side consistently; 8 of 15
    sectionals, 5 beds and 6 mattresses are swapped; chairs are too near-square
    to tell width from depth; data to review on the Django side - sectional
    173472 height 159, beds 172972 and 172974, missing bed/mattress heights.
  - **Sizes belong to a product type (2026-09-25, done).** A product size used
    to follow the customer to any type in the same family that could be
    measured the same way: a side-table 60 cm limit carried to coffee tables
    left 2 of 41, and a coffee-table 100 cm limit left 0 of 16 TV stands.
    - Now each type keeps its own sizes in the session; they come back (and the
      reply says so) when the customer returns to that type, and "any size"
      drops them. Room measurements are separate and always carry.
    - Checked: unit suite 4277/4277; an independent verification agent drove
      the real coordinator (all behaviours pass after two fixes it found - a
      system search erasing a saved size, and a restated size reported as
      dropped); live 15/15 (side table -> coffee tables not limited 3/3, sofa
      size comes back and is mentioned 3/3, "any size" clears 3/3, size kept on
      a price change 3/3, sofa -> sofa sets disclosed 3/3).
    - Session format stays `agent_state_v5`: the new field has an empty
      default, so live sessions still load. Rolling back to older code would
      refuse sessions that hold the new field.
    - Open, found during the check:
      - **Existing crash (not caused by this change):** a type change that
        states a size the new type cannot take - "make them sofa beds under
        100 cm wide" - sends it to discovery, which raises
        `UnsupportedDimensionRoleError`, and the turn fails with an error.
      - Minor: after a similar-product search, restating one size replaces the
        whole saved entry, so another saved size (e.g. a depth) is forgotten.
  - **Found in the carry check (2026-09-25):**
    - Fixed: "make them single seater sofas" searched for a one-seat sofa and
      found nothing (see issue 4), and a search that found nothing ended the
      conversation (see issue 9). An independent verification agent checked
      both against the real turn engine; one defect it found (a saved one-seat
      sofa search could not be refined) is fixed.
    - Open: "armchairs" is sometimes read as `lounge-chair` (1 product in
      store 50) instead of `chair`, which CLAUDE.md 7 says covers armchairs -
      2 of 3 live runs showed a single card.
    - Minor: the seating registry accepts any approved subcategory, not only
      seating ones.
  - **Unit tests added (2026-09-26)** for the per-type sizes, the seating
    registry and the zero-results next steps: 60 tests in
    `tests/unit/test_sizes_per_product_type.py`, `test_seating_rules.py` and
    `test_zero_result_next_steps.py`, running without the model or database.
    Each fix was then deliberately broken one at a time (15 breaks) and every
    break was caught. Full suite 4337 passed; live suite 38/38; the 16-turn
    saved-session check passes on the final code.
    - Noted while testing: a colour or style set aside never appears among the
      next-step counts in practice - when only the colour stood in the way,
      the colour last resort has already shown those products.
- Still to do:
  - A friendly frontend error card, plus timeouts and a retry cost budget.
    Worst case today: 3 decision + 4 query-understanding calls before a
    fallback.
- Open decisions for the user:
  - ~~update CLAUDE.md 12.4 (colour mapping) to match~~ - done 2026-09-25:
    12.4, 13.4, 13.5, 16.1, 17.1 and the new 21.1 updated;
  - re-label golden eval sections M and N;
  - bump the prompt version names (kept as v1 to avoid breaking a pinned
    test).

**Reported:** Many 502 errors appear in the application.

**Cause:** A 502 is `LLMResponseInvalidError`: the AI's answer broke a code
rule, and the code treated that as a server failure. Sources, most frequent
first:

1. **Decision model output breaks one of ~60 cross-field rules** in
   `CustomerAgentDecision` and its nested schemas. OpenAI enforces the JSON
   shape but not these rules. There is no retry and no fallback
   (`app/services/customer_decision.py`, `app/integrations/llm.py`).
2. **A follow-up change is rejected by the composer**: an unapproved colour or
   style, a malformed amount, or an unresolved relative price
   (`app/services/refinement_composer.py`, re-raised at
   `app/services/turn_coordinator.py:2995`).
3. **Invalid room measurements** from the decision model
   (`app/services/proposal_mapping.py`).

The log line `llm_response_schema_violation` does not record *which* rule
failed, so the real causes cannot be seen. Query understanding and designer
failures are already caught and turned into friendly replies; these three are
not.

**Proposed fix:**
1. Log which rule failed (field location and our own message, never the
   customer's input).
2. Retry the decision call once, telling the model which rule it broke.
3. If it still fails, give a friendly reply instead of a 502.
4. Turn harmless violations (such as an unapproved colour) into preferences
   rather than errors.
5. Longer term, reduce the decision model's responsibilities so there are fewer
   rules to break.

**Recovery ladder (agreed direction, 2026-09-24):** A 502 must never reach
the customer. Every AI-output problem goes down this ladder, stopping at the
first step that works:

| Step | What happens | Example |
|---|---|---|
| 1. **Repair** | Code fixes what it safely can without guessing: case and spacing ("beige" → "Beige"), "5k" → 5000 | "only beige ones" |
| 2. **Re-ask the AI once** | Send back *which rule* was broken, plus the approved values for that field; the AI answers again | "dark gray" → AI maps it to Grey + Charcoal from the list it is now given |
| 3. **Soften** | A value that still is not approved becomes a preference (ranking only) instead of a filter | "only neon ones" → preference, results still shown |
| 4. **Ask the customer** | If the meaning genuinely cannot be settled, ask one clear question with quick-reply chips built from real options | "By darker, do you mean Grey or Charcoal?" [Grey] [Charcoal] [Show both] |
| 5. **Friendly fallback** | Only if all else fails: a warm reply with a next step (issue 9), never an error screen | "Let me try that another way - want to see all grey sofas?" |

Only real outages (database, OpenAI or Pinecone down) remain errors, returned
as 503 with a friendly message and a retry option.

**Per source:**
- *Decision model rule violations:* steps 2 → 5, logging which rule failed.
- *Unapproved colour or style in a follow-up:* steps 1 → 2 → 3 → 4.
- *Malformed amount / unresolved relative price:* steps 1 → 4, e.g. "Cheaper
  than which one - the first or the second?"
- *Invalid room measurements:* step 4, e.g. "Is that 4 by 5 metres?"

**Measure it:** count each ladder step in the logs. If step 4 fires often for
the same kind of message, that is a prompt or vocabulary gap to fix, not a
customer problem.

### Every 502, with cause and reproduction (verified 2026-09-24)

A 502 happens only when `LLMResponseInvalidError` escapes the turn. It was
reproduced through the real `/v1/chat` endpoint, graph, runtime, coordinator,
composer and proposal mapping, with only the AI provider, catalog and Redis
faked. Each case is turn 1 "show me sofas" (200), then the follow-up below.

**Group A - the decision model's answer is rejected (most common).** The
decision call has no retry and no catch, so any rejected answer, or a refusal
with no structured output, becomes a 502 ("We could not interpret that
request. Please rephrase it.").

| # | Customer says (likely trigger) | What the model produced | Rule broken |
|---|---|---|---|
| A1 | "show more options" / "show me more" | refinement with no change | "a refinement delta that changes nothing is not one" |
| A2 | "20% cheaper than the second one" | percent written as `"20%"` | "a percentage must be a decimal figure" |
| A3 | "something cheaper than the second one" | relative price plus a strength | "a relative price operation must not carry max_strength" |
| A4 | "compare the second one" | only one reference | "a comparison needs at least 2 references" |
| A5 | any turn | no follow-up allowed, but a goal named | "a turn offering no follow-up has nothing to ask about" |
| A6 | "we're 40 people, it's for a majlis" | household of 40 | seating count must be 30 or less |
| A7 | a long multi-turn request | restated request over 300 chars | "String should have at most 300 characters" |
| A8 | "I like the first, make them sectionals" | design anchor on a refinement | "only a design handoff carries a design anchor" |
| A9 | ambiguous choice ("I'll take that one") | a clarifying question that also selects | "a clarification turn changes nothing" |
| A10 | "remove this one" in a room | replacement with no card named | "replace_product names the piece it changes" |
| A11 | "show me tables, I like this one" | focus on a product plus a new search | "focus cannot accompany a search that replaces results" |
| A12 | unusual or injection-like messages | refusal, no structured output | "no structured output returned" |

Each rule was confirmed to reject the shape shown. Which exact wording makes
the live model produce each shape is a likely trigger, not a guarantee;
logging which rule failed (fix step 1) will show the real frequencies.

**Group B - a follow-up change is rejected by the composer.** Confirmed 502.

| # | Customer says | What the model produced | Why it fails |
|---|---|---|---|
| B1 | "only beige ones" | colour `beige` (lowercase), strict | exact, case-sensitive match against `Beige` |
| B2 | "only dark grey ones" | colour `Dark Grey`, strict | not in the approved list |
| B3 | "under 5,000 SAR" | amount `"5,000"` | a comma breaks the number parser |
| B4 | "under 5k" | amount `"5k"` | shorthand not parsed |

Correct forms (`Beige`, `5000`) pass. Code: `refinement_composer.py`
`_approved` / `_decimal`, re-raised at `turn_coordinator.py:2995`.

**Group C - customer facts from the decision are rejected.** Confirmed 502.

| # | Customer says | What the model produced | Why it fails |
|---|---|---|---|
| C1 | "my budget is 12k" or "12,000 SAR" for a room | budget `"12k"` / `"12,000"` | not a plain decimal (`proposal_mapping.py` `_amount`) |
| C2 | "the room is 4 m long... actually 5 m" | room length stated twice | "a room has one of each" (`proposal_mapping.py` geometry) |

**Group D - unreachable today.** `MALFORMED_PERCENT` (`turn_coordinator.py`
`_relative_price_outcome`) and `RELATIVE_PRICE_NOT_RESOLVED` cannot fire: the
first is caught earlier as A2, the second is resolved before composition.

**Not 502 (already handled):**
- query understanding failures → friendly "search unavailable" (confirmed:
  200);
- designer failures → friendly design message;
- writer failures → fixed fallback text;
- database, Pinecone or OpenAI outages → 503.

Side note: `/v1/chat` accepts messages up to 2,000 characters, but query
understanding refuses anything over 1,000. A 1,001-2,000-character search
therefore gets a misleading "search unavailable" rather than a 502.

**Mapping to the recovery ladder:**

| Cases | Ladder step |
|---|---|
| B1, B3, B4, C1 | Step 1, repair (case-insensitive match; strip commas; parse "k") |
| Group A | Step 2, retry with the broken rule, then step 5, friendly fallback |
| B2 | Step 2, re-ask with the colour list, then step 3/4 |
| A1 | Issue 7, a "show more" action |
| A6 | Raise or remove the 30 limit - **done: one shared limit of 200 (`MAX_REGULAR_SEATING_COUNT`)** |
| C2 | Ask the customer which figure is right, or keep the latest |

### Agreed fix plan: the customer never sees an error (2026-09-24)

**Principle (user decision):** no customer ever sees an error screen. The
AI's reasoning resolves ambiguities; when the customer's intent genuinely
cannot be settled, they get one clear question with tap-to-answer chips.

**Layers, in order:**

1. **Format clean-up in code** (not ambiguity, just formatting):
   - case-insensitive colour/style match (`beige` → `Beige`);
   - strip commas ("5,000");
   - read "k" ("5k", "12k");
   - strip "%" ("20%").

   Instant, and saves an AI call.
2. **AI retry with reasoning.** When the AI's answer breaks a rule, send it
   back once with:
   - which rule was broken (our own rule text);
   - the approved values for that field (colour list, taxonomy);
   - the cards on screen.

   The AI reasons about what the customer meant and answers again. This covers
   group A (A3, A5, A7, A8, A11, A12) and B2 ("dark grey" → Grey, Charcoal).
3. **Ask the customer** only when *their intent* is unclear, never about our
   own mistakes. One question, with chips built from real options:

   | Case | Question |
   |---|---|
   | A4 | "Compare it with which one?" |
   | A9 | "Which one did you mean?" |
   | A10 | "Which piece?" |
   | C2 | "Is it 4 m or 5 m?" (if not obvious; otherwise keep the latest) |
   | B2 | "Grey or Charcoal?" (if still unclear) |
4. **If the retry still fails,** drop the part that cannot be understood, do
   the main action, and say what was not done, with a next step.
5. **Safety net:** anything still unresolved becomes a warm reply with a next
   step. The session is left unchanged, so the customer can simply carry on.

**Structural fixes that remove cases entirely:**
- A1 "show more options" → a proper show-more action (issue 7);
- A6 → raise the 30-person household limit (e.g. majlis, events).

**Beyond 502 - every other error also reaches the customer as conversation:**

| Situation | Today | After |
|---|---|---|
| Outage (database, OpenAI, Pinecone) | 503 error card | Friendly message plus a "Try again" button |
| Reply took too long | Endless spinner or gateway error | Time limit plus a friendly message (revised order step 2) |
| Conversation conflict / expired session | 409 error card | Silently start from the latest state, or "Let's pick up from here" |
| Unexpected bug | 500 error card | Friendly message; details logged with a trace id |

**Frontend:** `ErrorCard.tsx` currently shows the HTTP status, error code and
trace id to the customer ("HTTP 502 · llm_response_invalid"). Replace it with
an assistant-style message and a "Try again" button. Keep the trace id hidden
(available to support only).

**Monitoring:** log every ladder step:
- which rule failed;
- whether the retry fixed it;
- whether a question was asked;
- whether the safety net fired.

A rule that fails often is a prompt or schema problem to fix at the source.

**Done when:** every case A1-A12, B1-B4 and C1-C2 has a conversation test that
returns a normal reply (answer, results or one question), and no test can
produce an error status for a customer message.

---

## 7. Typing "show more options" shows the same products

**Status:** Fixed (2026-09-24).
- The decision model has `show_more` and `exclude_reference` on a search.
- Both run the buttons' own code path (`_rerun_excluding`), so typing and
  tapping give identical products (verified).
- "I don't like the second one, show me others" may set both.
- With no search on screen, it asks instead of failing.
- Live run: typed "show more options" now shows a new page; before it
  repeated the same 5 sofas.

**Reported:** Clicking the "show more options" button shows different
products, but typing "show more options" does not.

**Cause:**
- The button sends a fixed `more_options` action. It skips the AI and re-runs
  the current search, excluding the products on screen
  (`_apply_search_action` in `app/services/turn_coordinator.py`).
- A typed message goes to the decision model, which has no way to say
  "exclude what is shown": no such action or refinement field exists, and the
  prompt never mentions it.
- The prompt also says that for "just show me options", *"the options they
  asked for are the ones already there, and nothing needs running again."*

The model's possible choices therefore all fail:

| Choice | Result |
|---|---|
| Answer | Same cards stay on screen |
| New search | Same query in fixed id order, so the same 5 products |
| New search from the literal words | No product type found, so a clarification question |
| Refine search | No change to make, so a validation failure and a 502 |

The same gap exists for typed "not this one", which the frontend's exclude
button handles.

**Proposed fix:**
- Give the decision model a "show more" option, and a "not this one" option
  pointing at a card.
- Route both to the same code the buttons use.
- Remove the misleading prompt instruction.

---

## 8. The assistant does not ask how many people will sit, and does not use the answer for sofa searches

**Status:** Mostly done on `feat/agent-catalog-awareness` (2026-09-26).
- Done, fix 1: "show me sofas" shows results, then asks how many people will
  sit (sofas, sets, sectionals, while unknown). A stated need ("I need a sofa
  for the living room") asks it first. Checked live 2026-09-28.
- Done, fix 2: a living room asks the head count as one of its room
  questions, one per turn (CLAUDE.md 10.1); a count from an earlier sofa
  search is confirmed, never reused silently.
- Done, fix 4: a count no single piece seats goes to seating combinations
  (issue 4), and "a sofa for 6" is offered the sofa set that seats them.
- Still open, fix 3: the head count is not a session-wide customer fact. A
  count said in a search stays with that search and the room count stays with
  the room, so a later "show me sofas" is not sized for the household.

**Reported:** When designing a living room, and on a plain sofa search, the
assistant does not ask how many people will be seated. It should, so the
answer can be used.

**Cause:**
- **Asking:** the decision prompt discourages questions ("When in doubt, do
  not ask"). For a whole room, the household size is only asked if the budget
  is already known, as the second of at most two opening questions. For a plain
  sofa search, `seating_requirement` is an optional follow-up the prompt steers
  away from.
- **Using:** when the customer does state it ("family of five"), it is stored
  only as `room_project.regular_seating_count`. That field is read only by the
  Interior Design Agent for room plans, complements and advice. The single
  product search never reads it: `refinement_composer.py` does not use it, so
  a later "show me sofas" is not sized for that household.

**Proposed fix:**
1. **Sofa and seating searches:** show results first, then ask "how many people
   usually need a seat?" as the one follow-up question, unless it is already
   known. This answer changes what is shown, so it earns the question.
2. **Living room design:** include household size in the opening questions
   together with the budget (at most two, asked once), instead of only when the
   budget is already known.
3. **Store it once, use it everywhere:** keep household size as a
   session-level customer fact rather than only on the room project, and apply
   it to seating searches as a soft preference (rank matching seat counts
   first), not a hard filter.
4. **Link to issue 4:** when the household is larger than any single piece
   seats, go straight to the seating-bundle options.

---

## 9. Replies sometimes dead-end the conversation

**Status:** Mostly done (2026-09-30).
- Done: zero results. When nothing matches even after the allowed widening,
  code counts what setting each requirement aside would find (and, for a
  budget, where prices actually start), and the reply offers it as a yes/no
  next step - "Sofas here start at 990 SAR - shall I show you the most
  affordable ones?", "without the width there are 19 - want to see those?".
  The fixed zero-results fallback also names a next step now. Live 6/6.
- Done since (2026-09-26): backend quick-reply chips for the seating shape
  question and the room's piece picker; an over-budget seating request offers
  the closest real total ("about 3,700 - shall I show it?"); a room with a
  missing piece names it and gives a next step.
- Done since (2026-09-30, branch fix/room-around-picks): every reply now
  closes on one next step, decided in code (`app/services/next_step.py`) with
  chips: every pick - a second sofa as much as the first - is offered what goes
  with it (cross-sell, never "shall I compare them?"); picks with nothing
  paired offer a room around them, a detail /
  comparison / room each offer their own next move. A reply that still ends
  without a question gets the step's fixed question added - fixed fallback
  sentences included. The prompts now say "always leave a next step". The
  "I'm not able to answer that just now" reply after a second pick (the picks
  count "2" was refused by the number check) is fixed. Live: 22/22 scenarios
  end on a next step, twice.
- Still open:
  - "What goes with it" is offered only for types with reviewed pairings;
    16 types have none yet - draft in `docs/complements-draft-v2.md`, awaiting
    review;
  - **"Tell me more about the second one" is a thin dead end** (found live
    2026-09-28). The reply was only "Here it is on its own so you can take a
    closer look and decide whether it's the right direction for your room" -
    nothing about the product (price, size, colour, materials, how it suits
    the room) and no question or next step. A product-detail reply should say
    what the product is really like, from the card's verified facts, and end
    with one useful next step (compare it, see similar ones, or check it fits).

**Reported:** Sometimes the sales agent writes a message that stops the
conversation and leaves the user at a dead end, so they have to start
searching again themselves. This should never happen.

**Cause:** Three sources.

1. **The prompts push the agent to stop.** The decision prompt says "Deliver
   the useful thing and, most of the time, stop there", "When in doubt, do not
   ask" and "Most searches should come back with ... no question at all." The
   response prompt says "When the summary names no subject, ask nothing" and
   "say what you would do, and stop." These rules were written to stop the
   agent badgering. They over-corrected: *not asking a question* turned into
   *not offering any next step*.
2. **Fixed fallback sentences have no way forward**
   (`app/services/response_wording.py`), for example:
   - "I couldn't find anything matching that. It's worth trying a different
     description." (zero results)
   - "I wasn't able to put that together just now." (design handoff that
     produced nothing)
   - "I couldn't find another one of those to offer you, so I've left your
     current choice as it is."
   - "You haven't picked anything out yet, so there's nothing to show you
     here."
   - "I wasn't able to run that search just now. Please try again in a moment."
3. **Zero results are reported, never recovered from.** The response prompt
   says for zero results: "Say so plainly, and do not guess what the catalog
   holds." Nothing supplies alternatives (see issue 4), and a complement that
   finds nothing is silent.

**Proposed fix:**
1. **A "never a dead end" rule.** Every reply ends with a way forward: a
   suggestion, an offer, or quick-reply options. This is different from asking
   a question. "Here are the grey ones - I can also show sofa sets if you want
   more seats" guides without interrogating.
2. **Code supplies the next steps, the AI words them.** On zero results or a
   failure, code attaches concrete next moves built from facts:
   - related types this store stocks;
   - "raise the budget to X";
   - "show all sofas";
   - "remove the colour filter";
   - the seating bundles from issue 4.

   These are shown as quick-reply chips; the frontend already has
   `quickReplies.ts`.
3. **Rewrite the fixed fallbacks** so each one includes a next step, for
   example: "I couldn't find that exact match. Want to see the closest options,
   or try a different colour?"
4. **Rebalance the prompts:** keep "don't ask unnecessary questions", but
   replace "stop there" with "always leave them a next step".
5. **Add eval cases** that fail any reply with no next step, covering zero
   results, failures and empty complements.

---

## 10. Replies sound flat and AI-generated, not like a welcoming salesperson or designer

**Status:** Open

**Reported:** The writer should produce good sales and interior-designer
responses in a welcoming tone, instead of dead, AI-generated sounding
messages.

**Cause:**
1. **Many replies never reach the writer.** These branches use fixed sentences
   from `app/services/response_wording.py`, and they are the flattest replies
   in the app:
   - failures ("I wasn't able to run that search just now.");
   - room edits ("That piece will stay in the room.");
   - design handoffs that produced nothing;
   - fallbacks ("Here's what I found.").
2. **Clarification questions are shown verbatim from the decision model.** The
   decision model is a router, not a writer, and its question is passed
   through unedited.
3. **The writer's prompt is mostly prohibitions.** About 430 lines, dominated
   by "never", "do not" and "you are not given". The persona section asks for
   warmth, but the rest teaches caution. Models given that balance write
   defensive, hedged prose.
4. **The writer knows little about what the customer chose.** It is told how
   many products were picked and what kinds, never which ones or what they look
   like, so it cannot talk about them specifically.
5. **A failed figure check falls back to a fixed sentence.** When the numeric
   guard rejects a draft twice, the customer gets something like "Here's what I
   found."
6. **Same model settings for every job.** One reasoning-effort setting applies
   to routing, extraction, design and writing (`ZORY_LLM__REASONING_EFFORT`).
   The writer gets no settings of its own.

**Proposed fix:**
1. **Route every customer-facing reply through the writer.** Code decides
   *what happened* (failure, lock, clarification); the writer phrases it
   warmly with a next step. Keep the fixed sentences only as the last-resort
   fallback.
2. **The writer phrases clarification questions.** The decision model supplies
   the subject; the writer asks it naturally, with chip options.
3. **Rewrite the writer prompt voice-first.** A short voice guide (warm,
   knowledgeable, like a showroom designer), then 10-15 good vs bad example
   pairs covering search results, zero results, design advice, bundles,
   selections and follow-ups. Move the safety rules into a compact checklist
   at the end; the code guards (numeric guard, grounding) already enforce them.
4. **Give the writer design facts about chosen pieces** (kind, colour, style,
   size - no ids), so it can say "that walnut coffee table will warm up the
   grey sofa" instead of "your choice".
5. **Show a welcoming first message** for new sessions, with store-based
   category chips (F2).
6. **Give the writer its own model settings,** and consider a model chosen for
   natural writing.
7. **Add eval cases scored for tone**: warmth, specificity, a next step, no
   robotic phrasing ("Here are some options", "I've pulled together"). Use a
   rubric reviewed by a person, not only automatic checks.

**Related:** issue 9 (dead ends), issue 6 (fallbacks that replace errors must
also sound human).

---

## 11. The decision model is overloaded, and one slip fails the whole turn

**Status:** Open

**Reported:** Raised in the architecture review, and confirmed by the user as
a concern: the decider does too many jobs, which makes it hallucinate.

**Cause:**
- One structured call fills about 19 fields:
  - action;
  - product references;
  - refinement constraints (price, colour, size);
  - room edits;
  - design scope and revision;
  - customer facts;
  - purchase stage;
  - follow-up policy and goal;
  - commercial reason;
  - restated requests.
- Its prompt is about 600 lines, much of it patches for past incidents.
- OpenAI strict mode forces every field on every answer, so irrelevant fields
  get filled with junk. Cross-field validators then reject the answer (issue
  6).
- It is not given the category or colour lists it needs (G3, issues 2 and 5).

**Proposed fix - give each step one job:**

| Job today | New owner |
|---|---|
| Pick the action | Router (AI, small and fast) |
| Which product "the second one" means | Router points; code resolves (as today) |
| Restate a request spanning turns | Router |
| Price / colour / size changes | Query understanding, given the conversation (one extraction owner for new searches and follow-ups) |
| Room edits (keep / swap / remove) | Room-edit step (AI), only when needed |
| Customer facts (budget, household, likes) | Memory step (AI), run in parallel |
| Purchase stage | Code (count selections, comparisons) |
| Whether to ask a follow-up, and about what | Code (what is missing and not already asked) |
| Wording of any question | Writer |
| Commercial reason | Remove (only used for logging) |

The router's answer shrinks to about 4 fields: action, product pointer,
restated request, refinement yes/no.

**Techniques:**
- **One answer shape per action** (a discriminated union), so the model never
  fills fields that do not apply.
- **Give each step the lists it needs:**
  - the full taxonomy to any step that names a category;
  - the colour and style lists to any step that names one;
  - restricted schemas so it cannot write a value that does not exist.
- **Retry once with the broken rule, then fall back politely** (issue 6
  ladder).
- **Incidents go into the test suite, not the prompt.**
- **Right-size models:** fast models for router and memory; the stronger model
  for designer and writer.
- **Log each step separately.**

**Which AI step gets which knowledge:**

| Step | Full taxonomy | This store's categories |
|---|---|---|
| Query understanding | Yes (has it today) | **No, deliberately.** Otherwise it forces requests onto the nearest stocked type ("chandelier" → table lamp) |
| Designer | Yes | Yes, with counts and max seat counts |
| Router / decider | Yes (missing today, G3) | No |
| Writer | No | No; it sees the cards |

Code always decides validity and whether the store sells something.

**Order:**
1. Retry and fallback plus rule logging (issue 6).
2. Purchase stage and follow-up decision into code.
3. Refinements through query understanding (fixes 2, 5, 7).
4. Split out the memory step.
5. Shrink the router with one shape per action.

In the agent redesign (issue 1) these steps become tools.

---

## 12. "We don't sell that" is a dead end

**Status:** Open

**Reported:** Discussed with the user: when a customer asks for a product type
the store does not stock, the reply should say so honestly and offer an
alternative.

**Cause:** Query understanding correctly reads the request (e.g. `lighting` /
`chandelier`), but nothing checks it against the store's stock before
searching. The search simply returns nothing, and the customer hears "nothing
found", which reads like a failed search rather than "we don't carry that".
`CatalogCapabilityService` already knows what the store stocks but is not
used on this path.

**Proposed fix:**
- Before searching, code checks the resolved type against the store's
  capabilities.
- If it is not stocked, the reply says so plainly and offers the closest
  stocked alternatives as chips, chosen by the AI from the store's menu (F2)
  and validated by code: "We don't carry chandeliers, but here are our pendant
  lights."
- The alternative is always presented as an alternative, never as what they
  asked for.
- In the agent redesign, this is `catalog_overview` plus the loop.

---

# Planned Features

## 13. Greetings and small talk get a polite but empty reply

**Status:** Open (found live 2026-09-28)

**Reported:** Add greetings to the known issues.

**What happens now** (store 50, live):

| Customer | Reply |
|---|---|
| "hi" | "Hi! I'm here to help you find pieces that feel right for your home." |
| "hello" | "Hello! What can I help you find for your home?" |
| "salam" | "Salam! How can I help with your home today?" |
| "good morning" | "Good morning! What can I help you with today?" |
| "how are you?" | "I'm doing well, thanks - ready to help you find something that feels right for your home." |
| "thanks, bye" | "You're welcome - take care!" |
| "thank you" (after sofas were shown) | "You're welcome." |

Nothing breaks, but none of these moves the sale forward:
- **No introduction of what ZORY can do.** A first "hi" does not say it can
  find a single piece or design a whole room, and names nothing the store
  sells. The customer has to guess what to ask.
- **Some replies ask nothing.** "hi" and "how are you?" end without a question
  or a suggestion, so the customer is left to start from zero (issue 9).
- **"Salam" is not answered in kind.** A Saudi customer expects "Wa alaykum
  as-salam"; echoing "Salam!" reads as a bot.
- **"Thank you" mid-search is a dead end.** After sofas were on screen, the
  reply was only "You're welcome." - no offer to narrow, compare or look at
  what goes with them.

**Proposed fix:**
1. **A first greeting introduces ZORY in one line and offers a starting
   point** from what the store actually stocks (F2 source): "Hi, welcome! I
   can help you find a single piece or design a whole room - are you looking
   for something like a sofa, a bed, or a full living room?" Quick-reply chips
   for the two journeys.
2. **A greeting later in the chat** (they come back after a pause) picks up
   where they left off: "Welcome back - still looking at the beige sofas?"
3. **Answer greetings in kind**, including Arabic ones ("Salam" -> "Wa alaykum
   as-salam"), without switching the reply language unless they write in
   Arabic.
4. **Thanks and goodbyes close warmly but leave the door open** when something
   is on screen: "Glad to help - if you'd like, I can find a rug to go with
   the sofa you liked."
5. Handled by the decision and writer prompts (it is conversation, not a
   search); no fixed sentences, so it cannot become a canned reply.

**Related:** issue 9 (dead ends), issue 10 (flat tone), F2 (store-based
suggestions).

---

## F1. Select and Compare buttons on product cards

**Status:** Planned

**Requested:**
- A button on each product card to select it, so the selection is added to
  the chat.
- When two or more products are selected, a Compare button appears to compare
  them.

**Approach:** Follow the existing button pattern (`search_action`,
`bundle_action`). Button actions skip the decision model and run deterministic
code, so they are instant, cost no model call and cannot be mis-routed.

1. **Select / Deselect (toggle on each card).** The UI sends the card's
   position on screen, never a product id. The server resolves it against
   verified state and updates `selected_product_ids`. The reply is a short
   fixed confirmation with no model call, and the chat records it so later
   turns know about it.
2. **Compare (appears at 2+ selected).** The UI sends `compare_selected`. The
   server reads the selection from the session and runs the existing
   `ProductComparisonService`. The Writer may add a short comment on the table.

**Things to get right:**
- **Compare the selection, not screen positions.** Selections can span several
  searches, so earlier picks may no longer be on screen. The Compare action
  carries no positions; the server uses the stored selection.
- **The server is the source of truth for what is selected.** Each reply
  should tell the UI which cards are selected, and the UI renders the ticks
  from that. Otherwise a refresh or a typed "I'll take the second one" makes
  the screen and the assistant disagree.
- **Maximum 4 in a comparison** (the existing schema ceiling). With more than 4
  selected, disable Compare or let the customer choose which 4.
- **Typing and clicking must run the same code.** "Select the second one" and
  "compare the ones I picked" must route to the same handlers as the buttons,
  to avoid a repeat of issue 7.

**Changes:**

| Where | Change |
|---|---|
| Backend request (`app/schemas/`) | New button actions: `select` / `deselect` (by card position), `compare_selected` |
| Backend logic (`turn_coordinator.py`) | Route them to the existing selection update and comparison service; no new search or model logic |
| Backend reply | Include which presented cards are selected |
| Frontend | Select/Deselect toggle on `ProductCard`; a Compare button shown at 2+ selected |
| Decider | Ensure typed equivalents route to the same handlers |

## F2. Always show store-based category suggestions that follow the sale

**Status:** Planned

**Requested:** The agent should always show the categories the store offers,
and keep suggesting relevant ones based on the room type or wherever the
conversation is going. The list must come from what the store actually sells,
never be hardcoded.

**Current state:**
- `CatalogCapabilityService` already derives each store's categories,
  subcategories and active product counts from live catalog data. This is the
  right source.
- It is only used for whole-room planning and complements, never shown to the
  customer.
- It has no cache, so every call is a database query.
- `core_product.room_types` exists but is empty for all 1,036 store-50 rows,
  so the catalog cannot yet say which products belong in which room.

**Approach:**

| Part | Owner | Notes |
|---|---|---|
| The store's category menu | **Code** (`CatalogCapabilityService`) | Live, store-scoped, only types with active products; cached in Redis with a configurable TTL |
| Which 3-5 to suggest right now | **AI** (designer / agent) chooses **only from the store's menu**; **code** validates | Based on room type, what is selected or in the room, and where the conversation is going. Same reasoning the complement flow already uses |
| Fallback when no AI choice is available | **Code** | Store's types ordered by product count, minus what is already chosen |
| Shown on every reply as chips | **Frontend** | Also serves as the "next step" required by issue 9 |
| Clicking a chip | **Code**, button action | Deterministic search for that category, same handler as typing it (lesson from issue 7) |

**Rules:**
- Never suggest a type the store does not stock; code filters every suggestion
  against the store's menu.
- Leave out what the customer already chose, already owns, or turned down.
- Respect scope. If the customer says "only the sofa" or "just browsing",
  stop suggesting more pieces until they say otherwise (already a rule in the
  decision prompt).
- Show display names in customer words (`center-table` → "center table").
- No category list lives in code or prompts. Switching store changes the
  suggestions automatically.

**Later:** once Django populates `room_types`, room relevance can come from
catalog data rather than AI judgement.

**Related:** issue 9 (dead ends), issue 4 (seating bundles), and the
"we don't sell that" gap.

## F3. Let the customer choose the room's categories before the bundle is built

**Status:** Built on `feat/agent-catalog-awareness` (2026-09-26), in a different
shape from the plan below - see "What was built". Uncommitted.

**What was built (agreed with the user 2026-09-26):**
- **Rooms:** living room and bedroom, from a reviewed registry
  (`app/taxonomy/room_pieces_v1.yaml`) rather than from the designer's plan.
  - Tiers: essential (pre-ticked, removable), recommended (pre-ticked),
    optional (unticked). Only stocked pieces are offered.
  - Living room: essential sofa, center table, rug; recommended side table, TV
    table, floor lamp, wall art.
  - Bedroom: essential bed, nightstands x2; recommended wardrobe, rug, table
    lamps x2, TV table, wall art; mattress optional.
- **One question per turn, each once:** budget, pieces (chips with "Design my
  room" and "Choose for me"), how many will sit (living room), colour. "Just
  design it" skips the rest. Not the one-step checklist planned below: the
  user asked for separate turns.
- **The room is exactly the chosen pieces.** The designer adds only how each
  piece should feel.
- **Living-room seating sized to the head count.** A single piece, or a
  combination, weighed together with the rest of the room within the budget.
- **Missing pieces named, with a next step.** Fixes the reported reply "4
  pieces covered... 1 needed piece couldn't be included... remains to be
  resolved".
- **Head count confirmed, not assumed.** A head count from an earlier sofa
  search is confirmed ("is it for the 9 you mentioned?"), never reused
  silently. Fixes the reported "I did not specify seats": a sofa search for 9
  had silently sized the room, and the designer then planned an impossible
  single set for 9.
- Also: a chair need in a room never carries a seat filter, and room
  alternatives no longer trigger a seating combination.

- **Swapping one seating piece** keeps the head count: each seating piece
  carries its seat count, so its alternatives seat the same, and the reply
  counts real seats - "seating for all nine" only when true, and says so
  plainly when a room falls short (2026-09-26).

**Still open:**
- **Recomposing a built room** ("make it Japandi") goes through the designer
  as before, and does not re-apply the chosen pieces.
- **Other room types** (dining room, office) still use the designer-planned
  flow with the model's two opening questions.
- **The chip picker** has only been type-checked, not viewed in a browser (the
  browser tool was unavailable).

**Original plan (kept for reference):**

**Requested:** When the customer asks for a whole-room plan, show the
categories that would go into the bundle and let them choose which to include,
before jumping straight into building the bundle.

**Current state:** The whole-room flow goes straight through in one turn:
designer plans the needs → discovery per need → optimiser → bundle. The
customer first sees the categories only inside a finished bundle, and can then
only remove or swap pieces one at a time.

**Approach:** Split the existing flow at the point where it already divides:
after the designer's plan, before discovery.

1. **Plan.** The designer proposes the room's needs, filtered to what this
   store sells (existing behaviour). The plan is saved in the session as
   `room_project.design_needs`, but not yet searched.
2. **Show a checklist**, one step, all categories at once:
   - required and recommended needs are pre-ticked, optional ones unticked;
   - each shows the customer-facing name and its priority;
   - the customer can add a category from the store's menu (F2).

   Buttons: **Build my room**, and **Just build it** (accept the defaults).
3. **Confirm.** A button action carries the chosen positions. Code filters the
   saved plan and runs the existing discovery and optimiser. There is no second
   designer call: the plan is already made, and re-running it could change it.
4. **The bundle is shown** as today, with the existing swap, keep and remove
   controls.

**Rules:**
- **One step, smart defaults.** Show the whole list pre-ticked, never one
  category per question. The customer who does not care taps "Just build it"
  and gets a room immediately.
- Ask it **together with** the opening budget / household questions where
  possible, to keep the "at most two questions, once" promise.
- Only categories the store actually sells (F2 source).
- A category the customer adds is added to the plan as an optional need;
  budget allocation stays the optimiser's job.
- If they untick a required category, build without it and say what the room
  will be missing, rather than refusing.
- Typing ("skip the rug, add a floor lamp") runs the same handlers as the
  checklist buttons (lesson from issue 7).

**Changes:**

| Where | Change |
|---|---|
| `turn_coordinator.py` whole-room path | Stop after the plan; save it as pending; new confirm path runs discovery + optimiser on the chosen needs |
| Session state | Mark the plan as pending confirmation vs built |
| Backend request | New button actions: confirm chosen categories, add a category, build with defaults |
| Backend reply | The plan as a checklist (names, priority, pre-ticked) |
| Frontend | Checklist component with "Build my room" and "Just build it" |

**Rule change needed in CLAUDE.md:** section 10 says "propose a coherent
complete bundle" and "do not force the customer to pick every category
one-by-one." A single pre-ticked checklist is compatible with the second rule,
but section 10's flow and the "at most two opening questions" rule should be
updated to include the confirmation step.

**Related:** F2 (store category menu), issue 8 (household size in the opening
questions).

## F4. Simple "will it fit?" check

**Status:** Planned

**Requested:** Customers constantly ask whether a product will fit their room.
The agent should answer with simple approximate maths, e.g. "it's 220 cm wide
and your wall is 300 cm, so there's about 80 cm to spare". No floor plan, no
canvas, no exact geometry; approximate figures are enough today.

**Current state:**
- The designer is told never to promise a fit.
- Nothing compares a product's size with the room.
- What already exists:
  - room measurements the customer states are stored in the session
    (`RoomGeometry`: room length and width, ceiling height, usable wall
    lengths, doorway widths);
  - product sizes are in the catalog;
  - `dimension_semantics_v1` knows which stored column means "overall width",
    "depth" and "height" for each product type;
  - unit conversion already exists (`to_centimetres`).

**Approach: code does the maths, the AI explains it.**

| Check | Maths (code) | Example reply |
|---|---|---|
| Along a wall | product overall width vs usable wall length | "It's 220 cm wide; your 300 cm wall leaves about 80 cm." |
| Into the room | product depth vs room length/width, leaving walking space | "It's 95 cm deep, leaving roughly 2.3 m across the room." |
| Under the ceiling | product height vs ceiling height | Wardrobes, shelves, floor lamps |
| Through the door (rough) | product's smallest side vs doorway width | "Its smallest side is 85 cm and your door is 90 cm, so it should just go through. Worth measuring to be sure." |
| Room package | total footprint of chosen pieces vs floor area | "Together these take up about a third of the floor, which leaves comfortable space." |

**Rules:**
- **Always approximate and always hedged:** "about", "roughly", "should fit",
  "worth measuring". Never a guarantee. Placement, angles and doors opening
  are not modelled.
- **Code computes every number;** the AI never does the arithmetic. The
  numeric guard allows only figures the check produced.
- **Only trusted axes.** Use `dimension_semantics_v1`. For product types whose
  stored sizes are unreliable (beds, sectionals, sofa sets), say the fit cannot
  be checked reliably and ask for the product's measurements to be confirmed.
- **Missing data is said, not guessed.** If the room size is unknown, ask for
  it with one question (what is needed for this check only, e.g. "How long is
  the wall it's going on?"). If the product has no size or unit, say so.
- **Clearance figures are not hardcoded.** Walking-space allowances (e.g. about
  60-90 cm) come from configuration or from the designer's measurement
  guidance, recorded as general rules of thumb.

**Where it is used:**
- product detail and comparison when a room size is known;
- search results, where fitting products can be ranked first and a note can
  say which do not fit;
- room packages;
- a direct question ("will the second one fit?").

In the agent redesign this becomes a `check_fit` tool.

**CLAUDE.md change needed:** 15.1 and 17.2 say room fit belongs to the
designer and must never be promised. The update should allow deterministic,
clearly approximate fit checks by code, while still never guaranteeing a fit.

## 18. The store's catalog summary is re-read from the database every time

**Status:** Partly fixed 2026-10-25 (`feat/multi-agent-supervisor`): `overview()`
is cached in Redis (`OverviewCache`, key `zory:store:{id}:catalog_overview:{versions}`,
`catalog.overview_ttl_s`, 300 s by default, falling back to the database on a
Redis failure); the store shelf, every direction's colour check and every room
build read it. `capabilities()` is still read from the database each call.
Originally open (2026-10-06).

**What happens:** `CatalogCapabilityService` (`app/services/catalog_capability.py`)
has no cache - its own docstring says "No model, no cache". Every
`capabilities()` and `overview()` call runs a scoped aggregate query over the
store's active products, and a single turn can call it several times (the
question card, room questions, room planning, companions, the closest stocked
type, seating combinations, the store's currency).

**Why it matters:** for store 50 (1,036 active products) the query is fast.
Store 60 has 17,139 active products, stores 100 and 21 about 13,000 each, so
the same query will cost more per call, several times per turn, for every
customer.

**What CLAUDE.md says:** 9 - "Cache catalog capability summaries in Redis when
useful, with configurable TTL and safe invalidation/expiration behavior."

**Suggested fix:** cache the per-store summary in Redis, keyed by store (e.g.
`zory:store:{store_id}:catalog_overview:v1`), with the TTL in settings (a few
minutes). On a Redis failure, fall back to the database query rather than
failing the turn. Measure the query time on store 60 first to size the TTL.

**Reported:** found while reviewing multi-store readiness (2026-10-06).

## 19. "Show me sofas again" after another kind shows the whole seating category

**Status:** Fixed (2026-10-08). Cause: query understanding sometimes read a
named type ("sofas") as a general kind, under its rule "leave the subcategory
null when the customer named only a general kind". In direct calls it dropped
the type about 1 time in 18. The prompt (`query_understanding/v1.1`) now says
that naming a listed type, however phrased, sets it. After the change, 72 of 72
direct calls were correct, and general words ("seating", "tables") still stay
general. Eval case `sofas_again_keeps_the_type`.

The original report follows.

It was there before the cross-sell change, but that change made it easier to
hit.

**What happens:** "just show me sofas" → "just show me coffee tables" →
"show me sofas again, just show me" returns office chairs and chairs as "a
broad seating selection". The sofa subcategory is dropped, and only the
category is searched. "back to the sofas" works.

**Why it matters more now:** every pick replaces the search in progress with
the suggested kind (centre tables beside a sofa, CLAUDE.md 10.4). So "show me
sofas again" right after a pick is now a common path.

**What CLAUDE.md says:**
- 14.5 says a kind must not be guessed;
- 13.5 says a return to a type brings that type back;
- 10.4 says results for a whole category are never described as narrowed to
  one kind.

**Suggested fix:** find where the decision or query-understanding step loses
`commerce_subcategory` on "X again". It could be the decision's restatement or
the refinement composer treating it as a change within the category. Add an
eval case for it.

**Reported:** found by the QA review of the cross-sell feature (2026-10-08).

## 20. "I need a table" sometimes gets a typed question instead of the card

**Status:** Fixed (2026-10-08).

**What happened:** about 1 run in 8, "I need a table" got a plain typed
question ("What type of table are you looking for?") with no options to tap,
instead of the question card whose first question offers the kinds (coffee,
side, dining, TV...). CLAUDE.md 10.4 says a need naming only a category gets
its category's card, with the kind asked first.

**Cause:** the decision model sometimes chose to ask the question itself rather
than hand off the search. It fell back on its general rule "ask rather than
guess", because nothing said that a broad family ("a table", "a light") is a
search too. Query understanding never ran on those turns.

**Fix:** the decision prompt (`customer_decision/v1.3`) now says so under "A
NEW SEARCH FOR A KIND OF PRODUCT". A need naming only a broad family is a
search. The kind is the card's first question, so it is never a reason to ask,
and searching the family alone is not guessing a kind.

**Checked:** before the fix, 2 of 16 runs failed. After it, 32 of 32 passed
across `card_table_asks_kind_first`, `answer_card_table_dining`,
`card_light_asks_kind_first` and `show_me_tables_whole_category`.

**Reported:** found in the eval run for known issue 19 (2026-10-08).

## 21. "Not an L-shape, a simple sofa" for 7 people kept showing sofa sets

**Status:** Fixed (2026-10-08).

**What happened:** session `web-78eb3a1cc8f3`. The customer asked for a sofa
for 7 and was shown 7-seater corner sofa sets. They said "I don't want l shape
sofa rather a simple sofa". The reply said a simple sofa can't seat 7 and an
arrangement is needed, but offered no shape chips. "Yeah let's see those
options" then showed the same sofa sets again.

**Cause:** three faults combined.
1. The decision model did not read turning down the kind on screen as a change
   of product type, so the search stayed on sofa sets.
2. Even when it switched to sofas, the "another type seats them in one piece"
   step (CLAUDE.md 27.1) offered sofa sets again.
3. The combination planner answered "a single piece suffices", because sofa
   sets seat 7. So the arrangement question was never asked, and the reply
   offered to set the seat count aside instead.

**Fix:**
- The decision prompt (`customer_decision/v1.6`) now says that turning down
  the kind on screen ("not an L-shape, a simple sofa") changes the product type
  and keeps the head count.
- A multi-seat type the customer moves away from on a type change is
  remembered for that seat count (`SeatingOfferState.avoid_type`). It is never
  offered back, never used as a piece, and never counts as the single piece
  that makes combining unnecessary. The same seat count, including
  "show me more", keeps avoiding it.

**Checked:** replaying the conversation live, the third turn offers "Sofa +
armchairs · from 2,920 SAR" and "Separate sofas · from 3,230 SAR". Choosing
the first shows sofa + armchair combinations, and "show me more" shows three
new ones, none with a sofa set.

**Reported:** by the user (2026-10-08).

## 22. A chosen seating combination read as "one sofa, the second still to solve"

**Status:** Fixed (2026-10-08).

**What happened:** session `web-ae5aacf5ccf3`. For 8 people with separate
sofas, the customer chose option 2: two of the same 4-seater sofa. The reply
said "its 4 seats give us a strong starting point... with the second sofa
still to solve". It showed nothing to go with it, only a chip asking whether
to find what goes with their picks. Separately, the combination cards had no
buttons: no way to choose one, turn one down or see more except by typing.

**Cause:**
- **Wrong reply:** the combination was saved correctly, with a quantity of 2,
  but the reply writer was never told about it. It saw only the picks list,
  which holds each product once: one 4-seater against a head count of 8.
- **No products to go with it:** showing what goes with a pick ran only when
  the decision model called the turn an answer. Choosing a combination is
  labelled "show selection", so nothing was shown, and the generic next-step
  question filled the gap.

**Fix:**
- **Choosing has its own path** (`_choose_combination`), typed or tapped. It
  saves the choice and builds the combination from the catalog with its
  quantities and seats.
- **The reply is told what was chosen** (`chosen_seating`: pieces, how many,
  total seats, the head count), and its writer rule (`customer_response/v1.7`)
  says a chosen combination is complete.
- **The screen** draws the combination as "Your seating", then products that
  go with its largest piece.
- **New screen action** (`combination`: choose / dismiss / more), wired to
  Choose, Not this one and Show more options buttons on the combination cards.

**Checked:** 15 new unit tests in `tests/unit/test_seating_choice.py`. Live,
"i like option 2" got "Two of those 4-seaters will seat all 8 of you", the
chosen sofas, and centre tables beside them. The tapped buttons show new
arrangements, replace only the dismissed one, and choose with the same result.
Ten seating eval cases, four of them new, passed 20 of 20 runs.

**Reported:** by the user (2026-10-08).

## 23. "We are a family of two" showed 3- and 4-seaters, the first labelled best match

**What happened:** asked for a sofa, the customer answered the opening with "it
is for my bedroom and we are family of two". The cards were a 3-seater, then
two 4-seaters. The first carried a "Best match" badge, and the reply called it
"the closest overall match". Store 50 has 69 active 2-seater sofas, and none
was shown.

**Cause:**
- **Seat ordering:** a head count given in reply to the opening only orders
  results (`seat_preference`). The ordering treats every piece that seats *at
  least* that many as an equally good fit (`semantic_ranking._preference_match`,
  `capacity >= people`). For two people, 2-, 3-, 4- and 5-seaters all tie, and
  similarity to "bedroom" decides between them.
- **Best match label:** `response_view.best_match_first` checks only that
  semantic ranking ran, the sort is the default and the first card needed no
  widening. It never checks the first card against the head count, so a
  3-seater for two was badged and described as the best match.

**Fix:**
- **Seat ordering** (`semantic_ranking._preference_match`) now puts the closest
  seat count first: exactly the head count, then the fewest extra seats, then
  unknown seat counts, then too few. CLAUDE.md 10.5 already said "pieces
  reviewed to seat that many first".
- **Best match** (`best_match_first`) needs the first card to seat exactly the
  head count, when one was given.

**Checked:** the user's conversation replayed live 3 times: five 2-seaters
each time, with "Best match" on a 2-seater. 60 seat and opening eval cases
passed 60/60. 5,537 unit tests pass.

**Reported:** by the user (2026-10-09).

## 24. "The one I liked" was not understood, and liked cards had no buttons

**What happened (session web-e1e05121fa65):**
- "actually i like the one that i liked" got "Which one do you mean?", though
  only one product was liked.
- "the one i pressed like button on i want to buy that one" showed the liked
  product and said to select it, but did not add it to the picks.
- The liked cards had no Select, ♡ or More like this.
- The liked list also sat in a row above the message box, which is not wanted.

**Cause:**
- The model had no way to point at a liked product. The only "the one I liked"
  reference meant the single *pick* (`SoleSelectedProduct`, older than the ♡
  button), and there were no picks.
- Liked cards were drawn as a plain list. Only search results got card buttons.

**Fix:**
- **New reference `liked_product`:** the liked list by position, or the only
  like. Decision prompt `customer_decision/v1.11` and a `liked_count` in the
  state view.
- **Liked cards are `product_source` `liked`:** each has Select
  (`select_liked`), ♡ (`unlike`) and More like this (`more_like_this` with
  `liked`).
- **The tray shows picks only.**

**Checked:**
- Unit tests for the reference, the liked cards and More like this from a like.
- 3 new eval cases passed 6/6 live.
- In the browser, the liked cards carry all three buttons, Select adds the pick
  and shows what goes with it, and there is no liked row above the message box.

**Reported:** by the user (2026-10-09).

## 25. Narrowing by size asked three questions, then failed with a 422

**What happened (session web-cc9c20fbbeb5):**
- "Help me narrow these down" was answered with "What would you most like to
  narrow by?".
- "Narrow by size" was answered with "Which aspect of size?".
- "Length along the wall" asked for a maximum and a unit, and the next turn
  failed with HTTP 422.
- More broadly, a sofa's opening almost never asked how wide the space was.

**Cause:**
- **No route to Narrow down:** the model had no way to open the Narrow down
  card, so it wrote its own questions.
- **The 422:** "length along the wall" became the sofa's *length*, which sofas
  are not searched by (their along-wall size is their overall width).
  Refinements never checked the measurement against the size registry, so
  search refused it and the turn failed.
- **The opening:** the writer chose two of seven questions and almost always
  picked the room and the head count.

**Fix:**
- **Narrowing:** a new `narrow_by` field opens Narrow down, limited to the
  questions named.
- **The 422:** refinements refuse a measurement the kind cannot be searched by
  (`UNSUPPORTED_DIMENSION_ROLE`), and the model is corrected once.
- **The opening:** the space question is always asked where it is offered
  (`ALWAYS_ASKED`), simply.
- **A wall size** is the space the piece must fit, and the designer chooses
  the width that suits it (CLAUDE.md 10.10).

**Reported:** by the user (2026-10-09).

## 26. "Which one do you recommend?" said it could not see the cards

**What happened (session web-7cfe277471b8):** with centre tables on screen,
"which one do you recommend?" was answered with "I don't have the centre-table
options in front of me now".

**Cause:**
- **Wrong route:** the question went to the design specialist, which never
  sees the cards.
- **The writer could not see them either:** it only sees a turn's own cards,
  and this turn showed none.

**Fix:**
- **Routing:** a question about the cards on screen is answered directly.
- **What the writer sees:** a turn that shows no cards of its own is given the
  ones still on screen (`still_on_screen`, read fresh). It names them in words
  and picks one, with at most one alternative.

**Reported:** by the user (2026-10-09).

## 27. A bed picked never asked the room's size, mattresses ignored the bed's size, and "will this mattress fit my bed?" asked for the room

**Status:** Fixed (2026-10-10), behind `customer_agent.fit_after_pick`.

**What happened:** after picking a bed, the agent suggested mattresses in no
particular size and never checked the bed against the room. Asked whether a
mattress fits the bed, it asked for the room's length and width, then said the
room's size could not confirm the mattress - and closed on a generic question.

**Cause:**
- **No check at the pick:** the room's size was asked only when the customer
  asked "will it fit?" themselves.
- **No size link:** the catalog records no mattress size for a bed, and the
  designer's direction had no way to say one, so mattresses were ordered by
  colour and style only.
- **One rule for every fit:** "will it fit?" always asked for the room's size
  first (`fit_needs_room_size`), even for a mattress in a frame, where the room
  has nothing to add.

**Fix:**
- **At the pick:** a bed (reviewed: `briefs_v1.yaml`, `room_check_on_pick`)
  picked with the room's size unknown closes on its length and width, once a
  session; the size typed next is that question's answer, and the designer
  judges that bed in that room.
- **In the bed's size:** the designer reads the mattress width off the bed's
  listed size (`fits_inside_cm`), and mattresses in that width come first -
  the designer's reading, never a guarantee.
- **Piece in a piece:** "will this mattress fit my bed?" (`fit_with_piece`)
  never asks for the room; the designer judges it from the two pieces.
- **Found on the way:** the decision's response schema name, stacked from its
  optional parts, reached 75 characters; the provider refuses more than 64, so
  every turn failed. It is now capped (`_within_name_limit`), with a test for
  every combination of settings.
- **Found by the QA review, fixed the same day:**
  - The question stayed open all session, so a later "design my living room,
    5 by 6 m" was taken for the bed's answer and no room was planned. It is
    now answered only beside the list it was asked with, by a reply giving
    just the room's size with its unit, while the bed is still picked.
  - The reply could ask a question of its own in place of the room's.
  - "These start with the size made for your bed" was said even when no card
    was that size; now only when the first card is.
  - Switched off, the designer still got the new fit instructions; now it
    gets exactly the old ones, and any size it returns is ignored.
  - Smaller: a piece of a room being designed no longer asks, and a piece in
    a piece no longer marks every card as chosen.
  - Still open: a typed "I love the first bed, what goes with it?" does not ask
    the room's size. (The "Mattresses" chip under a bed now comes in the bed's
    size - see 28.)

**Reported:** by the user (2026-10-10).

## 28. A mattress search asks which room it is for and which style

**Status:** Fixed (2026-10-10)

**What happened:** "hey i am looking for matteress" got the opening "which
room is it for, and what style are you drawn to?", with room chips (Living
room, Bedroom, Office, Dining room, Other) and style chips (Minimalist,
Scandinavian). Neither question helps anyone choose a mattress.

**Cause:** the questions come from code and reviewed data; only the wording is
the model's.
- **No mattress questions:** `briefs_v1.yaml` has no family for mattresses,
  so they get `opening_default: [room, colour, style]` - the fallback meant
  for a category new to the store.
- **Colour dropped, style kept:** store 50's 7 mattresses are all White, so
  the colour question has one answer and is dropped (`product_brief._question`).
  All 7 are also "Minimalist, Scandinavian", but that is two values, so style
  is kept - though every mattress matches either answer, so it narrows
  nothing. The check counts values, not whether an answer tells the products
  apart.
- **Room chips are one fixed list** for every type, though
  `room_pieces_v1.yaml` already places mattresses only in the bedroom.
- **The writer had no choice:** it picks two of the questions code offers
  (10.5), and the offer was exactly room and style.

**Proposed fix:**
- Ask a mattress's size, the one thing that decides it. Store 50's mattresses
  are 120, 140, 150, 160, 180, 195 and 200 cm wide, one of each, so the chips
  can come from those real widths.
- With a bed already in their picks, take the size from it (the designer
  already reads it, 10.11) and ask nothing.
- Drop a question every product answers the same way (style here).
- Skip "which room?" for a type the room registry places in one room only.
- With nothing useful left to ask, show the mattresses.

**Fix:**
- A reviewed list of kinds not chosen by their look (`briefs_v1.yaml`,
  `not_by_look`: mattresses). They get no opening and are shown at once; no
  taste question follows their results; Narrow down offers the budget only.
  The reason is what a mattress is, not what this store's data happens to
  hold.
- With a bed among their picks, their own mattress search - typed, or the
  "Mattresses" chip beneath the bed - puts the size the designer read off the
  bed first (kept with the pick as `inside_sizes`), and the reply says so only
  when the first card is that size.
- Not done: asking the bed's size before showing mattresses. With store 50's
  seven mattresses, one per width, showing them is the better answer.

**Reported:** by the user (2026-10-10).


## 29. A room planned again undoes a piece the customer swapped in

**Status:** Open (found live 2026-10-10, testing on `bug-fixes`). Noted for
the owner of the whole-room flow; not changed.

**Seen:** a living room with a rug of 980 SAR. The customer swapped it through
the rug's Swap button for one of 620 SAR ("Use option 5 for the carpet"). Their
next message, "I'd like to add a finishing touch", was read by the decision
model as `design_handoff` with `design_scope: whole_room`, and the room was
planned again: the 980 SAR rug came back, and the reply did not say so.

**Cause:** a swap commits the chosen product as an ordinary suggested line, not
a locked one (`_apply_swap` → `_reoptimise`). A whole-room re-plan
(`_whole_room`, a revision) and every `_reoptimise` choose each unlocked role
again from scratch (by design: "Every role, not just the one that changed"),
so a piece the customer picked themselves is treated like one we suggested.
The same happens to any unlocked piece: in the same session a vase added
through a re-plan also replaced the sofa (since fixed for finishing touches,
which now pin every piece - CLAUDE.md 10.3).

**Proposed fix (for the owner to decide):**
- Treat a product the customer chose through Swap as theirs: lock it, or
  record it so later re-plans keep it (as `forced_product_id` does for a
  finishing touch) until they swap it again.
- Or, when a re-plan changes a piece they did not ask about, say so in the
  reply ("I switched the rug back to …") - the room summary would need to carry
  what changed.

**Reported:** found while testing the finishing-touch fix (2026-10-10).

## 30. "My budget is 15k" was never recorded, and the room came to 18,350 SAR without a word

**Status:** Fixed 2026-10-19 on `fix/room-budget-and-remove`: a room budget
said without a currency takes the store's, when its catalog prices in exactly
one (`_room_budget_in_store_currency`); a store with several still asks. The
decision model is also told the store's currency (`catalog_currency`), since it
was found asking "Which currency is the 15k in?" itself; a currency question
it asks anyway is corrected once. The other two proposals below remain open.

**Seen:** a living room. Asked for the budget, the customer said "my budget is
15k"; the reply said "That gives me a clear budget to design around" and moved
on to the pieces, seats (10) and colour (beige). The room was built from 12
pieces totalling 18,350 SAR - a 4-seater sofa, a 6-seat corner set, an
armchair, a 4,950 SAR console and the rest - and the reply said nothing about
the total or a budget.

**Cause:** the saved session has `room_project.budget: null` and `budget` in
`questions_asked`.
- "15k" carries no currency. `proposal_mapping._budget` never assumes one, so
  the figure is held back and `MISSING_PRICE_CURRENCY` is raised instead.
- That clarification lost to the turn's own room question (pieces): the
  primary action's question outranks a proposal's (`_ground`), and one question
  is asked per turn. The currency was never asked.
- The budget question is marked asked, so it is never asked again (CLAUDE.md
  10.1), and the room was built with no budget: the optimiser had nothing to
  stay under, so nothing was over, and nothing was said.
- The reply writer still said "a clear budget", because the customer's words
  were in front of it - not because one was recorded.

The store's currency is already used for a bare amount on the AI sales agent's
path (`customer_agent.agent_turns`, off by default), but not on this one.

**Proposed fix (for the owner to decide):**
- A room budget said without a currency takes the store's single currency, as
  the agent path does; ask only when the store prices in more than one.
- Never mark the budget question asked while no budget is recorded.
- When a room is built with no budget, or over the one recorded, say so with
  the real total, and offer to trim (optional pieces first).

**Reported:** by the user (2026-10-19).

## 31. Swapping a room piece offers no Compare, and a choice after comparing goes to the cart

**Status:** Fixed 2026-10-20 on `feat/room-cart-goes-with`. The session keeps
the swap (`room_swap`: the piece, the room's revision, the options search)
while the room is unchanged and the search is still for that kind of piece -
paged or narrowed ("cheaper ones", "only grey") alike, the room's own pieces
always left out - and every reply says so (`swap_context`). A choice of one of its options - typed, or
"Take the first" after comparing them - swaps it into the room, never the
cart. Swap options carry Compare, keep "Use this ..." through a comparison,
and never include what the room already holds (the piece being swapped first).

**Seen:** a room package on screen, Swap tapped on a piece: the options came
with "Use this sofa" only - no Compare. Typing "compare these" did compare
them, but choosing one afterwards ("Take the first", or typed) put it in the
cart instead of swapping it into the room.

**Cause:** a swap in progress is known only to the console, never to the
server.
- The console hides every card button but "Use this …" on swap options
  (`ProductCard` pick mode), Compare included.
- The server returns which piece the options are for (`swap_context`) but does
  not keep it in the session. The console holds it and drops it on any typed
  message, so a typed "compare these" ends the swap.
- After that the options are an ordinary list: "Take the first" is a select,
  and a select goes into the cart.

**Proposed fix (for the owner to decide):**
- Keep the swap in the session (which room piece, which list of options) until
  the options leave the screen or a piece is chosen.
- Show Compare on swap options; the comparison's "Take the first" / "Take the
  second", a typed "I'll take the second", or "Use this …" on the comparison
  all swap that option into the room, never into the cart.
- Keep the console's swap mode across a typed message while the same options
  are still on screen.

**Reported:** by the user (2026-10-20).

## 32. "What would finish the room?" suggested nightstands for a bed in the cart, not the room

**Status:** Fixed 2026-10-20 on `feat/room-cart-goes-with`: with no piece
named and a room being designed, the room's finishing touch comes first
(`_complement`); a lone product in the cart is the anchor only when no room is.

**Seen:** in the store's widget, a bed already in the cart (from an earlier
chat - the cart is the shopper's), a living room being designed: the room's
"Add a finishing touch" chip showed nightstands.

**Cause:**
- The widget sent the chip's words only (`"What would finish the room?"`),
  without its `bundle_action` `finishing_touches`, so the words were read by the
  decision model instead of acting exactly.
- That typed path took the one product in the cart - the bed - as the piece
  to complement before looking at the room being designed.

**Widget, still to do:** send each chip's `bundle_action` / `product_action` /
`search_action` with its words, as the console does.

**Reported:** by the user (2026-10-20).

## 33. A second action while a turn is running is lost with "This conversation moved on"

**Seen:** in the console (session `web-59afad784aa6`, 2026-10-23). The customer
repeated "beige wardrobe, less than 250 cm" (10:53:01), then started a
comparison (10:53:17) before that reply came back (10:53:22). The comparison
ran, but its reply was replaced by "This conversation moved on while that was
being prepared. Please try again."

**Cause:**
- Both turns started from the same saved revision (4). The first saved
  revision 5; the comparison's compare-and-set save was then refused
  (`SessionConflictError`) and its reply discarded - by design, so one turn
  never silently overwrites another.
- The console lets a second message or the Compare button go while a turn is
  still in flight. Turns take 15-60 s, so this is easy to do.
- The refused save is not logged, so the lost turn leaves no trace.

**Still to do:** the console waits while a turn runs (send and Compare
disabled, or the action queued and sent after); a refused save is logged as a
warning. The widget needs the same.

**Reported:** by the user (2026-10-23).

## 34. A liked product is bookmarked, but its look never shapes later searches

**Seen:** in the console (store 21, 2026-11-02). Liking several beige sofas
keeps them in the liked list, but the next sofa search is ordered exactly as if
nothing had been liked.

**Cause:**
- `like_product` and the ♡ tap only add the product to
  `liked_product_ids`. Every agent sees the liked list in its brief (colour,
  styles, size), so "the one I liked" and Nora's matching work.
- The ranking already has a tier for taste learned from likes
  (`RankingLean.learned_colours` / `learned_styles`,
  `app/services/semantic_ranking.py`), but nothing sets it any more - left
  over from the scripted flow.
- The prompt tells agents to call `remember_taste` when the customer says a
  taste or taps "More like this", not when they like a product.
- The liked list lives in one chat; unlike the cart it does not follow the
  shopper into their other chats.

**Proposed fix (one of):**
1. Prompt: Sara keeps the look with `remember_taste` when they like several
   products of the same colour or style.
2. Code: fill the learned tier from the liked products' colours (same kind
   only) and styles - it only orders, never hides, and ranks below what they
   said.

**Fixed (2026-11-02):** both parts, the code way.
- A search the customer asks for (and its pages) leans to the liked
  products' look - colours from liked pieces of that kind, styles from any -
  in the existing learned tier: after what they said and what they avoid,
  before a designer's direction; it orders and never hides
  (`app/services/liked_look.py`, `search_products`, `leaning_to_liked` in the
  facts). Matched searches, more like this and what goes with a pick are
  unchanged; a sort they asked for ("cheapest") is never leaned, and a colour
  or style they said to avoid is never leaned to. The lean is worked out when
  a search starts and kept by its pages.
- The liked list follows the shopper into their other chats beside the cart
  (`ShopperCart.liked_product_ids`; a record kept before has none and leaves
  the chat's own), and joins the account's when a guest signs in (newest
  `customer_agent.max_likes` kept).

**Status:** Fixed.

**Reported:** by the user (2026-11-02).

## 35. Nora's room questions offer chips that only promise an answer

**Seen:** reproduced on store 21 (2026-11-02), four new rooms (three living
rooms, one bedroom):
- The size question offered "I'll share the measurements" (or "I'll provide
  the measurements") in 4 of 4.
- The budget question offered "I'll enter my budget" / "Help me set a budget"
  (or "I'll give my budget" / "Help me set it") in 2 of 5 openers.

Tapping one answers nothing: Nora must ask again and the customer types the
figure anyway - one wasted turn of 15-60 s. "Design without measurements" and
"I don't know the size" are fine; they are complete answers.

**Cause:** the prompt (`app/prompts/agents/v2.py`, Finishing) says choices are
"tappable answers to the question your reply asks", but not that a chip must
be the answer itself. For a question whose answer is a number, the model makes
a chip that promises one. The reply check only requires a question beside
chips.

**Decided (2026-11-02, after review):** the room is asked as **one plain
question in words** - "What's your room size?" - with no form and no choices,
and never about doors, windows, the TV or the walls: the designer works with
the size. A two-step form (size, then what is on each wall, with TV for TV
rooms) was built and tested, then dropped on review as too many questions.
Kept from that work: a chip must be an answer in itself, never a promise to
answer, so the budget and the size are asked with no chips
(`app/prompts/agents/v2.py`, `RespondArgs.choices`). Walls the customer
mentions on their own are still recorded with `note_room`. The form code was
not kept.

**Status:** Fixed (prompt only).

**Reported:** by the user (2026-11-02).

## 36. Nora steps into a single-product search to ask the room's size, and never its kind

**Seen:** reproduced on store 21 (2026-11-02), three single-product journeys:
- "I need sofas to seat 8 people" -> added the first sofa -> Nora answered the
  add: "What are the room's length and width, and where are the door, window
  and TV?" (chips "Share room details" / "I don't know yet"). The customer
  said "next one", Sara took it, and the room question was dropped.
- Added a sofa -> "show me a rug that goes with it" -> Nora showed rugs, then
  asked the same question.
- Added a sofa -> "I want another sofa for the same room" -> Nora asked the
  same question and showed nothing.

In all three, the session's `room_project.room_kind` stayed empty: she asked
the size but never which room it is.

**Cause:** three prompt rules (`app/prompts/agents/v2.py`):
- "Their room" (shared by Sara, Nora and Salman): ask "when sizes start to
  decide (a second sofa in one room, a rug) and the room is unknown ... its
  length and width, and where the door, window and TV are, as one question".
- Nora's matching: "Before the next seat in a seating goal, if their room is
  unknown, ask its size and where the TV and window are".
- Nora's room section: "When the context has no room size and it would
  decide, ask its length and width and where the door, window and TV are".

Nora gets these turns for good reasons - the next piece of a seating goal is
handed to her for matching, as is "something that goes with it" and "another
sofa for the same room" - but once she has the turn the rules make her ask.
Nothing tells any agent to work out or ask the room's kind outside a whole
room.

**Why the kind matters:** a size recorded with no room cannot
be matched to a later "design my living room"; and what goes with a piece
differs by room (the room guide is by room kind).

**Direction (revised 2026-11-02 after the senior's review - ask less, let the
designer work):**
- **The room's kind is never asked.** Nora works it out from what is already
  said or bought (a bed: bedroom; a dining table: dining room; "for my
  majlis") and records it with `note_room` when it is plain; otherwise it
  stays unknown and she designs without it.
- **The size is asked only when it decides the next piece** - the next seat
  of a seating goal, a rug, a coffee table for their sofa, another sofa for
  the same room, "will it fit?". Never for a first piece, a lamp or a vase.
  One plain question, as 35 decided ("What's your room size?"), nothing
  about the walls.
- **Asked once, at most.** Answered, it is kept for the whole chat
  (`note_room`). Declined, or the customer carries on without answering,
  it is never asked again in that chat (`declined_size`): the next pieces
  are shown unsized, and the customer can still give the size any time.
- Dropped from the earlier proposal: the room-kind chips (Living room /
  Majlis / Bedroom / Other) and a separate "question waiting" record - an
  extra question and extra machinery the review asked to avoid; whoever
  takes the next turn reads the question in the conversation.

**Rechecked live without changes (2026-11-02, store 21, 10 conversations):**
- Right already: only the size is asked, in plain words - never doors,
  windows, TV or which room; no promise chips; no size question for a first
  piece (a coffee table) or a lamp; the rug for a sofa shows rugs **and**
  asks the size once, and is not asked again when the customer carries on.
- Still wrong: "another sofa for the same room" asks the size with no sofas
  shown, and asks it again when the customer answers "something in grey"
  (2/2); a seating goal's next piece ("3 seats") asks the size with no
  sofas shown (2/2).

**Agreed behaviour (2026-11-02), as the rug already does:**
1. Always show something: a customer who asked for products gets them in the
   same reply.
2. Ask the size once, beside the products, never instead of them, with why
   in a few words.
3. Ignored or declined, never asked again in that chat; the next pieces are
   matched by look only.
4. Given later, used at once (the pieces that fit lead, and why).

Example - "I want another sofa for the same room": Nora shows sofas that go
with the beige one and asks "What's your room size? Then I can make sure the
two fit together"; the customer says "something in grey"; she shows grey
ones with no size question.

**Status:** Open.

**Reported:** by the user (2026-11-02).

## 37. Stock: the agents never know how many are left, and a room's pairs go into the cart as one

**Seen:** testing store 151 (2026-11-02). A room Nora designed held two art
canvases and two floor lamps; "add to cart" put in one of each, and nothing
said so. A typed "add two of these" is cut to one the same way.

**Cause:**
- `core_product.stock_quantity` exists (filled by the Salla import) but the
  agent service never reads it: not in `ProductListing`, not in any facts.
- The live store check before the cart (`StoreCartCheck`, Salla storefront
  `max_quantity`) already limits each line to what the store will sell - so
  the cart is right - but the shortfall is not reported in the reply.
- Store 151's figures look like placeholder data: 12,724 of 12,764 active
  products have exactly 1 in stock (highest 6), on Salla's demo store - the
  same pattern as its "1 review, no rating" on every product. Store 21:
  5,201 filled, 212 at 1, up to 999. To confirm on the storefront first.

**Agreed rules (2026-11-02):**
- Stock never chooses a product. Nora designs by colour, style, size and
  budget exactly as today; Sara searches as today. No filter, no ranking.
- A piece the room needs more than one of - an identical pair or set of
  lamps, side tables, nightstands, dining chairs - is **the same product
  first**. Only when the store has fewer than needed does Nora fall back to
  **the closest-matching product** for the rest (e.g. one lamp of the chosen
  one, one of the closest match) - and **never mentions it**: the room is
  presented as designed, with no word of stock or a fallback (as CLAUDE.md
  10.1: never the work behind the room).
- Unknown stock counts as available (store 50, store 21's empty rows, any
  store that does not send it). The live store check at the cart stays the
  final word, since the database can be stale.
- Nothing is cut silently: when the cart takes fewer than asked, the reply
  says which pieces and how many went in, and offers the closest match for
  the rest.
- Sara: asked for more than one when fewer are left, she says so before
  adding ("only 1 of these is left - shall I add it and find a similar
  second one?"). A last piece may be said when it helps a decision, never as
  invented urgency (as discounts, CLAUDE.md 37).

**Plan:**
1. Read `stock_quantity` into `ProductListing` (an optional field, absent
   when the store left it empty; add it to `PRODUCT_DATA_COLUMNS` and the
   startup check). Agents get `stock_left` only where it matters: when a
   quantity above it is asked or planned, or when it is 1.
2. Room engine (`app/agents/operations/rooms.py` / optimiser): after a piece
   with quantity > 1 is chosen by look as today, if its known stock is below
   the quantity, keep that product for what is in stock and fill the rest
   with the next-closest look of the same piece (a second line, within the
   share-upgrade similarity margin; else the next by look) - costed in the
   same budget. Nora is not told to explain it; the room is shown as
   designed.
3. `add_room_to_cart` and `add_to_cart` return what the store refused or cut
   (`refused_by_store` with the kept quantity, as `add_to_cart` partly does
   today) and the prompt says to report it and offer the closest match.
4. Prompt (Sara, Nora, Salman): the stock rules above, in a few lines.
5. Tests: unit tests for the listing field, the engine's same-product-first
   fallback (enough stock / short / unknown), cart reporting; live store 151
   and 21 cases - a room with a pair, "add two of these".

**Built (2026-11-02):** as planned, plus what the QA review found:
- stock read into listings (never sent to a client); a room's pairs are the
  same product first and the closest look for the rest, at build time and
  after every swap, revision or change; no two pieces use more of a product
  than the store has; each half keeps its part of the budget share;
  `no_more_in_store` tells Nora alone, so she never offers "the same one"
  (`app/services/room_stock.py`, `app/agents/operations/rooms.py`);
- the cart: a line never asks for more than the store has, one note per
  product with how many were asked and kept; the cart's + refuses past the
  stock too, and every refused tap is in the conversation's language
  (`app/services/picks_words.py`).
- Verified live on store 151 (Salla confirms one per order there): rooms with
  pairs go into the cart whole; "add two" says only one was left and offers
  the closest match; "+" in an Arabic chat answers in Arabic.
- "Make both nightstands the same" once left one nightstand: `change_room`
  put the one product in at quantity 1. Now one product in place of several
  pieces of its kind takes all of them (and their budget share), so the
  stock rule keeps a pair; Nora answers a "make them the same" on a last one
  by keeping the coordinated pair, with no question.
- Second QA review (2026-11-02), fixed: the step after a swap or change is
  part of its price - the total quoted is the total saved, and nothing is
  dropped to make room; it repeats until every piece fits the stock (sets of
  three); turned-down products are kept through it and preferred against
  (used only when no other look would complete a pair); two products for two
  pieces keep each piece's design; an unreadable stock on the cart's + is no
  limit. Big sets on a store with one of everything keep the current flow
  (closest matches), by decision.

**Status:** Fixed.

**Reported:** by the user (2026-11-02).

## 38. Nora puts the same art canvas in a room twice

**Seen:** in rooms Nora designs (store 151, 2026-11-02, and before): wall
art comes as two copies of one print.

**Cause:** no code rule - two lines of Nora's design knowledge
(`app/prompts/agents/design_knowledge.py`) combine:
- "art in proportion - a long wall often takes two or three pieces, or one
  large one", and
- "Say more than one of a piece only when the room needs that many of the
  same piece - a matching pair either side of something".
She wants two artworks and the only way to say two is a quantity on one
piece, so the engine fills "wall art x 2" with the same canvas twice.

**Agreed direction:** identical pairs are for symmetry pieces - lamps either
side, side tables, nightstands, dining chairs. Art (and mirrors, plants,
vases, statues) in more than one is either **a set sold as one** (one piece,
quantity 1) or **different pieces that go together** (two pieces in the plan,
each found by its own look), never the same print repeated.

**Plan:**
1. Design knowledge: say the above plainly where pairs and art are described.
2. Optionally a reviewed list of kinds never bought as identical multiples
   (art-canvas, mirror, plant, vase, statue) checked in
   `app/services/room_design.py`: a quantity above 1 on those is refused with
   "plan two pieces, or a set" - so the rule holds whatever the model writes.
3. Live check: rooms with a long wall (living room, majlis, bedroom) on
   stores 21 and 151 - art comes as a set or as different pieces.

**Cause, confirmed (2026-11-02):** two layers. Nora's instructions gave "art x 3
for a long wall" as an example of a quantity, so she planned one art piece x 2
in every saved room; and once she planned two separate art pieces, each was
searched on its own and both took the same best print - nothing stopped two
pieces of a room using one product.

**Fixed (2026-11-02):**
- Reviewed list `bought_once` in `room_pieces_v1.yaml` (art canvas, mirror,
  plant, vase, statue, wall clock), validated at startup.
- `room_design.py` refuses a quantity above one on those kinds
  (`never_the_same_one_twice`), telling Nora to plan separate pieces or a set.
- The room's product limit (`app/services/room_stock.py` `allowed`) is one for
  those kinds, so a second piece takes the next-closest look - at build time
  and after every swap, revision or change.
- Prompt (v2.51) and design knowledge (v7): identical pairs are for symmetry
  pieces; art is different works that go together, or a set.
- Live, store 21: 6 of 6 rooms with no print repeated (two or three
  different prints where a room had several).

**Status:** Fixed.

**Reported:** by the user (2026-11-02).


## 39. Sizes are missing from the comparison, and size searches refuse many kinds

**What the customer sees:** comparing a sofa with a sofa set, the sofa has
Overall width / Depth / Height rows and the set has none. Asking for
"nightstands under 50 cm wide" or "chairs under 90 cm tall" returns cards that
were never filtered by size.

**Cause:** the size rules (`dimension_semantics_v1.yaml`) were reviewed on
store 50 alone and listed only the kinds whose columns looked reliable there.
Every other kind - sets, sectionals, nightstands, lights, most decor - had no
roles, so search refused its sizes and the comparison, which reads the same
rules, showed no size rows. Stores 21 and 151 list sizes for most kinds.

**Fixed (2026-11-03):** a store's listed size is trusted like its price.
- With `discovery.size_by_side` (on), every kind is searched and compared by
  its sides: the longer side is the width, the shorter the depth, height is
  height. No per-store rule.
- `flat_kinds` (rug, art, mirror, wall clock, hanger, bedding, yoga mat): two
  sides - the two largest of the three listed sizes, wherever the store put
  them (the smallest is the thickness). "Tall" or "long" is the longer side;
  no depth. Store 151 lists many hangers as -/66/55 and store 50 some art as
  120/2/90; both now read as their real two sides.
- A pair of sides reads for every kind.
- Prompt (v2.52, v2.53): a set, corner sofa or hanging light is the listed
  size, never "the whole set is that size"; art's "tall" is its longer side.
- The comparison needed no change: its rows follow the same rules.

- Live, stores 21 and 151: nightstands under 50 cm wide, chairs under 90 cm
  tall, sofa sets under 300 cm and a 200 x 300 rug all filtered by size; a
  comparison of sofa sets shows Overall width / Depth / Height, said as the
  listed size. A product the store lists no size for still shows none.
- Live after the flat-thing fix (stores 151 and 21): "wall hangers under 80 cm
  wide" now includes store 151's hangers listed -/66/55; "art under 100 cm
  tall" and "wall art 90 x 60" are filtered on both stores, the 90 x 60 set
  store 151 lists as 90/-/60 included.
- Live across stores 21, 151, 50, 145 and 101 (2026-11-03): floor lamps by
  width and height, sofa sets, corner sofas, chandeliers, vases, Arabic art,
  comparisons of corner sofas, sofa sets and chandeliers, and a room's rug and
  sofa options (none offered under the designed size) all behave as above.
- Store data the rule now trusts as listed (the stores' to correct):
  store 50 lists 28 of 31 sofa sets by one piece (about 100 x 100), so they
  pass "sofa sets under 200 cm wide"; about 50 floor lamps (stores 21, 151,
  101) carry their height in `length` and no height, so they drop out of
  height searches and fail narrow width limits; some vases list their height
  in `length` too.
- Found on the way (not from the size rule): on "a console 120 x 40" with
  nothing within 5% (store 145), Sara said the unit was missing instead of
  offering the closest - the search summary only said "sizes: yes" and the
  tool gave no nearer size. Fixed (2026-11-03): the summary names the size
  that ran ("120 x 40 cm"), and a size nothing meets on a customer's own
  search shows the closest sizes, nearest first, said as such
  (`ClosestSizeChange`, `relaxation.closest_size_steps`); a loose size of any
  kind widens 5% then 10% first. Prompt v2.54.
  Live: "a console 120 x 40" (store 145, twice) - "there isn't one at exactly
  120 x 40 cm; the closest is 120 x 35", no unit question; "a rug 170 x 260"
  (store 21) - the closest, 170 x 240, first; "a sofa about 205 cm wide" -
  widened, said, and its next page; "a mattress 160 x 200" (store 151, listed
  with no sizes) - the mattresses shown and said to be the closest; an exact
  match still shows alone.

**Status:** Fixed.

**Reported:** by the user (2026-11-03).

## 40. A chip page stalled once and came back with no new cards

**What happened:** after a bed and two lamps were in the cart, a tap on the
"Wall art" chip (session `web-e7f127da1507`, store 151) went straight to Salman
as intended, but his wall-art search never finished. The turn's work deadline
stopped it about 20 s in, and Salman replied without new cards, describing card
4 of the earlier grid as if it were the answer. The turn took 38 s.

**What the logs show:** the search started (`companion_search_seeded`) and its
database step never reported back; no error was logged, because the deadline
cut it off before the database's own timeouts (connect, 10 s pool, 15 s
command) could fail.

**Checked (2026-11-12):** nine replays of the same tap on copies of the
session - three one after another, six at once - all returned five wall-art
cards in 10-15 s. With temporary timing logs, the wall-art pool query (5,588
products) took 0.65-2.3 s, ranking about 17 ms and loading the cards
60-300 ms. Most likely a one-off delay reaching the remote staging database
(AWS Mumbai) from a local machine, such as a stale connection being checked
or reopened.

**If it happens again:** look at the database connection settings for idle
connections (`db.pool_pre_ping`, `db.pool_recycle_s`, `db.connect_timeout_s`),
and log which step a deadline cut off. Also worth a fix of its own: when a
search is cut off, the reply should say the page did not load and offer to
try again, not describe the earlier cards.

**Status:** Open - not reproduced.

**Reported:** by the user (2026-11-12).

## 41. "I am looking for a king size bed" sometimes shows beds without asking first

**Seen:** on staging (store 151, 2026-11-15). The same first message, sent in
10 new chats, showed beds at once 7 times and asked first 3 times (a colour
question with colour chips). Sara is meant to lean to asking two or three
questions before the first products.

**Cause:** no code rule - two lines of Sara's instructions
(`app/prompts/agents/v2.py`) pull different ways:
- "A standard size name - a single, double, queen or king bed or mattress - is
  a size you know: **search** its usual width range on the shorter side" reads
  as an instruction to search now; and
- "when they named enough to go on ('a 3-seater beige sofa under 4000'), show
  at once" leaves "enough" to her judgement. A kind plus a size is enough 7
  times in 10.

The asking rule itself ("lean to asking first ... two or three questions,
fewer when they had said some") says a size answers one question, so the
look (colour or style) should still be asked.

**Measured (staging, store 151, 2026-11-15):** 16 first messages, 5 new chats
each. Only messages carrying a **size** go either way; every other kind of first
message is consistent:

| First message | Showed at once |
|---|---|
| a kind only ("I need a sofa", "show me beds", "any rugs?", Arabic) | 0/5 each |
| a kind and a colour, style or seat count ("a grey sofa", "a modern coffee table", "a 3-seater sofa") | 0/5 each |
| a kind and a standard size name ("a king size bed", "a queen bed", Arabic "سرير كنج") | 2/5, 3/5, 2/5 |
| a kind and measurements ("a rug around 2 by 3 metres") | 1/5 |
| a kind and two or three details ("a grey 3-seater sofa", "a beige king size bed") | 5/5 each |

So the conflict is the size line: a seat count or a colour reliably leaves the
look to ask, a size does not.

**Possible direction (not agreed):** word the size-name line as how to read
the size when she searches, not as a cue to search; and say what "enough to go
on" means - the kind with its look (a colour or a style), as in the example,
so a kind and a size alone still get one look question.

**Fixed (2026-11-15, prompt `agents/v2.80`):** the size line now reads as how to
read a size when she searches ("when you search, use its usual width range"),
and says a size - a size name or measurements - is one detail answered, like a
colour or a seat count, with the look still hers to ask.

Measured locally after the fix (store 151, 5 chats each unless said):

| First message | Showed at once: before (staging) | After |
|---|---|---|
| "I am looking for a king size bed" | 9/15 | 3/15 |
| "I want a queen bed" | 3/5 | 1/5 |
| "I want a rug around 2 by 3 metres" | 1/5 | 0/5 |
| Arabic "أبحث عن سرير كنج" | 2/5 | 0/5 |
| "a king size bed, just show me", "a rug 2 by 3 metres, just show me" | - | 5/5 each |
| every other first message | unchanged | unchanged |

Size-only first messages now show at once about 1 time in 8 (4 of 30), down
from about 1 in 2; "just show me" still shows at once every time. The 64-case
chat regression set passes.

**Tested more (local, 2026-11-15, 10 chats each):**

| First message | Showed at once |
|---|---|
| "I am looking for a king size bed" | 4/10 |
| "I need a queen size bed" | 0/10 |
| "show me single beds" | 1/10 |
| "do you have double beds?" | 2/10 |
| sofa 220 cm, coffee table 100 cm, rug 160 by 230, desk 120 x 60, wardrobe under 200 cm, Arabic single bed, Arabic sofa 220 cm | 0/10 each |
| "I want a king mattress" | 10/10 - correct: no mattress in store 151 lists its size, so nothing can be confirmed king, and her rule is to show the closest at once and say so |
| "a grey king size bed" | 3/10 - she asks one style question the rest of the time, which her rules allow |
| "show me queen beds, just show me the options" | 10/10 |

Full conversations from a size opener (king, queen, rug 160 by 230, Arabic
single bed; 5 each, answering her first chip each time): one or two questions,
then products - never more than two, and every conversation reached products.

Measurements are now consistent; standard bed sizes mostly ask, with king beds
still showing at once in about a quarter of chats (7 of 25 after the fix).

**Tried and not kept (2026-11-15, prompts `agents/v2.81`-`v2.83`):** defining
"enough to go on" for every kind (the kind with two details, one of them a
colour or style) made size openers consistent - king beds asked first 5/5, 155
of 165 first messages as expected across seven kinds - but it shortened the
questions for sofas: "I want a grey sofa" often went style, then products, and
the seats were never asked, before or after the products (on `main` every sofa
conversation asks the seats first). Kept the smaller v2.80 change instead.

**Stress test of v2.80 against `main` (2026-11-15, store 151):** 33 first
messages over seven kinds, English and Arabic, 5 chats each, on both. Only size
openers moved, the way the fix intends - "a king size bed" showed at once 1/5
(main 3/5), "a queen size bed" 1/5 (4/5), Arabic king bed 0/5 (1/5), "a king
bed under 3000" 2/5 (5/5); kind-only, look-only, "just show me" and three-detail
openers are the same on both, and two-detail openers move by one or two either
way, as they do between runs. Full conversations: never more than three
questions, every one reaches products, bed openers now ask one or two (main
mostly none); sofas still get the seats asked (9 of 10). The 64-case chat
regression set passes.

**Status:** Much reduced, kept at v2.80 - king beds still show at once in about
one chat in four. Fully consistent would need code to tell Sara which questions
are still open, rather than wording.

**Reported:** by the user (2026-11-15).

## 42. "Forget what you know" is offered as a one-tap choice

**Seen:** in the console (store 21, 2026-12-01, branch `feat/same-store-memory`).
After "what do you know about me?", Sara offered **"Forget what you know"**
beside "View my cart" and "Keep shopping" - in a chat where nothing was
remembered any more (an earlier chat had already forgotten it all). Tapping it
runs `forget_me`, which deletes the shopper's whole memory in this store with
no confirmation.

**Cause:** no instruction - "what do you know about me?" invites a "forget"
option, and nothing tells the agents that forgetting is never offered.

**Fix, if wanted:** one rule in the agents' instructions: forgetting is never
offered as a choice; it happens only when the shopper asks in their own words.

**Status:** Open - logged, not fixed (the user is happy with step 1 as built).

**Reported:** by the user (2026-12-01).

## 44. After an add to cart, the grid of kinds sometimes never shows

(43 is the guest sign-in issue CLAUDE.md and docs/same-store-memory-plan.md
refer to.)

**Seen:** in the console (store 21, 2026-12-29, prompt `agents/v2.174`). After
adding the black corner sofa, there were no kind tiles and none of the usual
chips. Salman wrote "A gold or black floor lamp could complement its style.
Would you like to browse floor lamps for the sofa?" with his own chips "Yes,
show floor lamps" and "Not now".

**Cause** (trace `00e47aa5c348442589a83f08fc8984a7`):

- The turn was slow before the grid began. Nora's first `cross_sell_advice`
  named a colour outside the approved list in `avoid_colours` and was sent
  back, so she planned twice. Her model steps took 4-10 s each.
- `what_goes_with` searches the grid's kinds one after another. Rugs, centre
  tables and floor lamps took under a second each. Wall art in store 21 has
  5,367 products: reading that pool took 2.7 s on an earlier add, but this
  time it gave no answer for about 17 s.
- The work deadline stopped the turn mid-tool. The grid is all or nothing, so
  the three kinds already found were lost too. Salman's reply-only call then
  wrote its own question and chips.

Why the wall-art read stalled this time is not known. A busy database is the
likeliest cause.

**Fix, if wanted:**

- Search the grid's kinds side by side.
- Give each kind its own short time limit, and show the grid without a kind
  that is too slow. Here that would have shown rugs, centre tables and floor
  lamps, with the code-built chips.

**Status:** Open - logged, not fixed (the user said "not now").

**Reported:** by the user (2026-12-29).

## 45. A sofa matching both the colour and the style can lose its place to one matching only one

**Seen:** live on store 21 (2026-12-30, prompt `agents/v2.186`).

- "Show me grey scandinavian sofas": only card 1 of the nine was grey and
  Scandinavian. Cards 2-9 matched one of the two: grey sofa sets in Modern
  styles, and Scandinavian corner sofas in light grey. The store has 9 grey
  Scandinavian corner sofas, and none of them made the page (session
  `web-2673ef087223`).
- "I'd like a beige classy sofa": only cards 1, 3 and 6 were beige and
  classy, while the store has 19 (10 corner sofas, 3 sofas, 6 sets). Cards 3
  and 6 came after beige sofas in other styles (session `web-3b7f64cbaa0b`).

**Cause:** the order's first sort asks one yes-or-no question - does the
product's stored colour, style or main material match what they asked for
(`_colour_or_style_match`, `app/services/semantic_ranking.py`)? A sofa matching
both and a sofa matching one both get "yes" and land in one group. Inside it,
the Pinecone similarity decides, and to an embedding "grey" and "light grey"
are close neighbours, so the light grey ones can win. The types also take
turns inside the group, which gave the grey Modern sofa sets cards 2, 5 and 8.

**Fix, if wanted:** count how many of the named things a product matches -
colour, style and main material, each once - and put those matching more
first. Similarity still orders inside each group, and nothing is hidden.

**Status:** Open - logged, to fix later (the user said "lets fix it later").

**Reported:** by the user (2026-12-30), checked live the same day.

## 46. "I don't like these" after the grid of what goes with a pick asks "more like these, or something different?"

**Seen:** in the console (2026-12-30, prompt `agents/v2.188`). After an add,
Salman's grid showed four kinds - Center Tables, Rugs, Table Lamps, Wall Art.
The customer said "I dont like these". Sara answered "No problem." and asked
"Would you like more like these, or something different?" with Show similar
options and Show different options.

**Expected:** another grid of other kinds that go with the piece just added -
for example side tables, floor lamps, vases and cushions in place of the four
shown - from Salman, as the first grid was.

**Cause:**

- Sara's rule for cards turned down with no reason (behaviour simulator
  scenario 08, `app/prompts/agents/v2.py`) covers any cards on screen, the grid
  of kinds included, and the supervisor sends "I don't like these" to her. That
  question fits a list of products of one kind, not a grid of kinds.
- `what_goes_with` (`app/agents/tools/sales.py`) cannot show other kinds: it
  always builds the grid from Nora's plan and the most stocked reviewed kinds,
  so asked again it would show the same four.

**Fix, if wanted:**

- A grid of kinds turned down is Salman's: the supervisor and Sara hand it to
  him.
- `what_goes_with` leaves out the kinds this grid showed (kept on the session
  beside the grid), and Nora plans the next kinds for the same piece without
  them, so the new grid leans to the piece's look as the first did.

**Status:** Fixed (2026-12-30, prompt `agents/v2.189`) as above: the grid keeps
the kinds it showed (`active_search.kinds_shown`, `kinds_passed_over`), the
brief names it (`grid_of_kinds`), Sara hands a turned-down grid to Nora, who
plans other kinds (`cross_sell_advice`, refused `kinds_already_shown` when it
names only those), and Salman's `what_goes_with` leaves them out
(`left_out_already_shown`). Extended the same day (`agents/v2.190`, the user
asked): "show more" and "I already have these" beside the grid bring other kinds
too, unless they name a kind or a product (`more_results` refuses
`grid_of_kinds_on_screen`). Tests: `tests/unit/agents/test_grid_turned_down.py`.

**Reported:** by the user (2026-12-30).
