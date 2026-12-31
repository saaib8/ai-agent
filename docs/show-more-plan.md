# Show more: 9 found, 3 shown at a time

Agreed with the user, 2026-12-14. Built the same day.

## What the shopper sees

A product search in the chat ("show me sofas under 3000") finds up to **9**
products and shows the first **3**. A **Show more** button under them reveals
the next 3, and once more the last 3. With all 9 on screen the button is gone;
"show me more", typed, still asks Sara for the next ones, as today.

Example: 9 sofas found. The shopper sees sofas 1-3 and Show more; one tap shows
4-6; another shows 7-9; no button after that.

## Decisions

| Question | Decision |
|---|---|
| What Show more does | The next 3 of the 9 already found appear at once. No message from Sara, no wait for the model, no request to the server. |
| Fewer than 9 found | Only what was found is shown (4 found: 3, then Show more for the 4th). Nothing is widened to fill up to 9. Widening (a little over budget, a seat more) still happens only below 5 matches, as today (`relaxation.target_candidates`, 5). |
| After 9 | Nothing: the Show similar options and Show different options buttons (2026-12-15) were removed on 2026-12-29. The shopper types "show me more" or "something different" (docs/follow-up-questions-plan.md). Since 2026-12-30 the two come back as chips only when cards are turned down with no reason ("I don't like these options"). |
| Where | Any agent's `search_products` (Sara's, Nora's, Salman's) and its pages (`more_results`), More like this, a kind's page from the grid after a pick (`what_goes_with` `show_kind`) and a room piece's options (`room_piece_options`). Unchanged: Salman's grid of kinds after an add (`what_goes_with`), a photo search, comparisons, the cart and the liked list. |

## How

- **Settings, not code** (CLAUDE.md 3.1): `customer_agent.search_fetch` (9) and
  `customer_agent.search_shown_first` (3). The other lists keep
  `customer_agent.presentation_limit`.
- **The search finds 9.** `search_products` and `more_results` pass the
  pipeline `presentation_limit=search_fetch` (it already takes one per call,
  `app/services/search_pipeline.py`). Relaxation's target is untouched, so a
  pool of 4 is shown as 4.
- **The reply says how many show first.** The search presentation carries
  `shown_first: 3` (`ChatPresentation`), only on a chat search; a client draws
  that many and reveals the same number per tap. Absent, it draws them all, so
  an older widget still works.
- **Words from the server** (docs/widget-display-contract.md): the button's
  label in `labels` ("Show more" / Arabic), like every other card word.
- **Sara** knows all 9 by place - "the seventh one" works, and Select, Compare
  and Like work on any of them. Her reply describes cards among the first 3
  (they lead: best match first), never one still hidden unless the shopper names
  it. Prompt version bump.
- **What is showing is not sent**: "the beige one" and "the cheapest" are
  matched among all the list's cards, opened or not. Sending the count from the
  widget was built and reverted the same day (2026-12-14): getting it exactly
  right needed the list's number with it and the count kept through likes and
  adds, and a hidden card picked this way is named by place in the reply, so
  the shopper sees it.
- **Seen and paging**: all 9 are the list on screen (`presented_product_ids`),
  so "show me more" pages past all 9 and "the second one" means the second card.
  Cards still hidden count as seen, since the shopper could reveal them.
- **Console**: `ProductGrid` shows `shown_first`, a Show more button revealing
  that many more per tap, hidden when all show.

## Tests

- A chat search returns up to 9 products and `shown_first` 3; More like this,
  a kind's page and room options still return 5 and no `shown_first`.
- A pool of 4 returns 4, unwidened; a pool of 3 matches still widens as before.
- `more_results` pages past all 9.
- Console: 9 cards show 3, then 6, then 9, then no button; 4 cards show 3 then 4.
- Live: evals subset, plus a console check of the button.

## Open

- **More like this**: left out above, as it is a card's button rather than a
  search in the chat. Say if it should show 3 at a time too.
