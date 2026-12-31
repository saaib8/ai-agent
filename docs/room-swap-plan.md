# Room Swap Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. This repository is never committed by an agent: the user owns all history writes, so there is no commit step.

**Goal:** Swapping a piece of a designed room works the way the behaviour simulator's scenario 10 does, and the updated room comes back with Salman's grid of what goes with it.

> **Changed 2026-12-30: no grid after a swap.** The customer decided the updated
> room is shown on its own, as today, with its usual chips. Tasks 2-5 and the
> grid parts of Tasks 6-7 are dropped and their code removed; design points 2
> (the grid), 3 and 8 no longer apply. Task 1 is built (`tests/unit/agents/test_room_swap.py`).
>
> **Built and checked live 2026-12-30 (`agents/v2.187`, store 21):** Task 1, plus
> Nora's wording for a no (one short line, asks nothing) and the which-piece
> question (six chips, the rest named inside it), and "Swap a product" routed to
> Nora (Salman hands it to her). Live: options always came as cards; a no showed
> the room with its three chips; a yes applied the held table and raised the
> budget; a second Swap a product asked which piece.
>
> **Then (`agents/v2.188`):** a chosen table was once replaced by Nora's own
> `revise_room_piece` after Use this; it is now refused in a turn where the
> customer's change was applied (`their_choice_stands`). Live: the chosen table
> stayed after every yes (2/2), no revise after their change. The which-piece
> question still sometimes adds "You can also type ..." (3 of 6 clean).

**Architecture:** Fixes to the room engine's swap, accept and decline (`app/agents/operations/rooms.py`, `app/agents/tools/design.py`) and to the screen (`app/agents/screen.py`). After a committed swap, a fixed path in `app/agents/team.py`, like the one after an add: Nora plans what goes with the piece just put in (`cross_sell_advice`), then Salman shows it (`what_goes_with`). Both reach the piece through a new product reference, `RoomPiece`. The screen draws the room and the grid together. The grid's kind pages carry "Add to room".

**Tech Stack:** Python 3.12, FastAPI, LangGraph, Pydantic v2, pytest; console React + TypeScript.

**Spec:** this conversation's agreed design (2026-12-30), restated in "The design" below.

## The design (agreed 2026-12-30)

1. When the customer asks to swap a piece ("Swap a product" → "Coffee table"), its options are **always** shown as cards with **Use this**. Nora may look again (cheaper, another size), and the newest list replaces the old one. She never hides the list while offering it.
2. **Use this** within budget, or **yes** to an over-budget swap, gives:
   - Nora's (or Salman's) one line: the piece is in, and the room is within its budget, or within the raised budget;
   - the **updated room package**;
   - under it, **Salman's grid** of what goes with the room. It shows four kind tiles, one product per kind, planned by Nora for the piece just put in. Kinds the room already holds are left out. A tile opens that kind's page;
   - chips: **Swap a product · Add the room to my cart** (or Add remaining products). "Add finishing pieces" is dropped beside the grid, because the grid does that job.
3. On a kind page opened from that grid, each card's button is **Add to room**. It runs `add_to_room`, which asks first when over budget. It never puts the product in the cart.
4. **No** to an over-budget swap shows the room as it was, with its chips. Nora writes one short line and asks nothing. Cheaper options are no longer offered here; "Swap a product" still finds them.
5. **Yes** applies the product the offer holds, whatever list is on screen by then.
6. Once a swap is applied or declined, that piece's options no longer count as on screen.
7. The "which piece?" question never puts a line of its own outside the question. Pieces beyond its six chips are named inside the question.
8. The grid only follows a swap. It never follows the first design, a revision, a removal or `change_room`.

## Global Constraints

- Never commit or push; no Co-Authored-By lines.
- No record ids in tool arguments: a room piece is named by its place in the room package (`RoomPiece.position`), as `PresentedOrdinal` names a card.
- The grid's tiles, chips and Add to room come from code (`app/agents/screen.py`), never from a reply's words.
- Every prompt change bumps `app/prompts/agents/v2.py` `VERSION` to `agents/v2.187` (and `luna_layer.py` to `agents/luna-layer.9` if `luna_layer.json` changes).
- `agents.max_hops` stays 3: Nora (swap) → Nora (plan, only when she did not plan in her swap hop) → Salman.
- Frontend files are hand-formatted (single quotes, no semicolons); never run prettier.
- New features get tests; the unit suite stays green (`uv run pytest tests/unit -q`).

## Review Focus

1. **The yes to an over-budget swap, then the grid.** `accept_over_budget` must mark the swap exactly as `swap_room_piece` does, so the grid follows it too (Task 4's accept test).
2. **A swapped-in kind with nothing to pair in this store.** `what_goes_with` returns no grid, and the room must still be drawn with all three of its chips (Task 5's empty-grid test).
3. **The hop budget runs out** (`last_call`, or `max_hops` reached). The turn ends on the agent's reply with the room shown and no grid, never on the fixed reply (Task 4's budget test).
4. **A swap split for stock** (two cards for one piece). The swapped-in piece is the first card holding the chosen product (Task 2's stock-split assertion).
5. **A companion tile tapped on a later turn.** Salman still finds the anchor from the brief (`designer_plan.room_piece`) after the room has changed again, and refuses with `piece_not_found`, never a wrong product, once that piece is gone (Task 6's stale-piece test).

---

### Task 1: No, yes, options always shown, stale options

**Files:**
- Modify: `app/agents/operations/rooms.py`: `swap()` gains `held_product_id: int | None = None`.
- Modify: `app/agents/tools/design.py`: `accept_over_budget_tool`, `decline_over_budget_tool`.
- Modify: `app/agents/screen.py`: `keeps_the_screen`, `presentation`.
- Modify: `app/agents/views.py`: `options_on_screen_for_room_piece=open_room_options(state)`.
- Test: `tests/unit/agents/test_tool_rules.py`, `tests/unit/agents/test_room_chips.py`.

**Interfaces:**
- Produces: `RoomOperations.swap(state, context, piece: int, option: int | None, *, allow_over_budget: bool, held_product_id: int | None = None) -> RoomOutcome`. With `held_product_id`, `_option` is skipped; the `_is_piece` check and the pinned costing are unchanged.
- Produces: `_always_shown(work: TurnWork) -> SearchShown | OptionsShown | None` in `screen.py`: the last kind grid or room options of the turn.

- [ ] **Step 1: Write the failing tests**
  - `test_a_yes_applies_the_held_product_after_the_list_changed`: an over-budget swap is held, then room options with `cheaper` replace the list (the held product is not in it), then `accept_over_budget` → status OK, the room holds the held product, `swap_budget_offer is None`.
  - `test_a_no_shows_the_room_as_it_was`: a held swap, then `decline_over_budget` → payload is `RoomShown`, the room's products are unchanged, `room_swap is None`, `swap_budget_offer is None`.
  - `test_a_room_shown_after_a_no_carries_its_chips`: presentation of that turn with a reply that asks nothing → three room chips.
  - `test_room_options_are_shown_even_when_the_reply_keeps_the_screen`: a turn with `OptionsShown`, `show="unchanged"` → `keeps_the_screen(...)` is False and `presentation(...).products` are the options, `product_source == "room_options"`.
- [ ] **Step 2: Run them and see them fail**
  Run: `uv run pytest tests/unit/agents/test_tool_rules.py tests/unit/agents/test_room_chips.py -q -k "held_product or as_it_was or after_a_no or keeps_the_screen"`. Expected: 4 failures.
- [ ] **Step 3: Implement**
  - `accept_over_budget`: call `rooms.swap(..., offer.bundle_ordinal, None, allow_over_budget=True, held_product_id=offer.chosen_product_id)`. The `options_expired` check is gone, and so is `presented_product_ids`.
  - `decline_over_budget`: `room_outcome(await rooms.current(...))` with `swap_budget_offer` and `room_swap` cleared in its state; still `no_offer_to_decline` without an offer.
  - `keeps_the_screen`: `show == "unchanged" and _always_shown(work) is None`. In `presentation`, `screen = None if keeps_the_screen(show, work) else _always_shown(work)`.
- [ ] **Step 4: Run the tests and see them pass**
  Run: the same command. Expected: 4 passed.

### Task 2: The swap names the piece it put in

**Files:**
- Modify: `app/agents/tools/design.py`: `swap_piece_tool`, `accept_over_budget_tool`.
- Create: `app/agents/after_swap.py`.
- Test: `tests/unit/agents/test_after_swap.py`.

**Interfaces:**
- Produces: the fact `"swapped_in_piece": int` (the room-package place of the first card holding the chosen product, after stock splits) on a committed `swap_room_piece` or `accept_over_budget` of a piece swap, and only then.
- Produces, in `app/agents/after_swap.py`: `SWAP_TOOLS = frozenset({"swap_room_piece", "accept_over_budget"})`; `swapped_piece(work: TurnWork) -> int | None` (the last OK record of `SWAP_TOOLS` with `swapped_in_piece`); `planned_after_swap(work: TurnWork) -> bool` (an OK `cross_sell_advice` after that record); `grid_after_swap(work: TurnWork) -> bool` (an OK `what_goes_with` with a kind-cards payload after it).

- [ ] **Step 1: Write the failing tests**
  - `test_a_committed_swap_names_the_piece_it_put_in` (facts include `swapped_in_piece == 3`).
  - `test_a_held_swap_names_no_piece`.
  - `test_a_yes_names_the_piece`.
  - `test_a_stock_split_names_the_first_card_of_the_chosen_product`.
  - `test_swapped_piece_reads_the_last_swap` (pure `swapped_piece` / `planned_after_swap` / `grid_after_swap` over fake records).
- [ ] **Step 2: Run them and see them fail.** Run: `uv run pytest tests/unit/agents/test_after_swap.py -q`.
- [ ] **Step 3: Implement.** Compute the place from `group_bundle_cards(committed_state.room_project.bundle_items)`. Add a facts `next` for Nora: "call cross_sell_advice for room piece {n} (which: room_piece) - kinds the room does not hold - then hand_back needs_sales to salman".
- [ ] **Step 4: Run them and see them pass.**

### Task 3: `RoomPiece`, a way to name a piece of the room

**Files:**
- Modify: `app/schemas/product_reference.py` (new member), `app/services/reference_resolver.py` (its case), `tests/unit/test_provider_schema_compatibility.py`, `tests/unit/test_turn_result_contract.py` (member lists).
- Modify: `app/agents/tools/design.py`: `cross_sell_advice` accepts a piece of the room under way.
- Modify: `app/services/cross_sell.py`: `live_plan`.
- Modify: `app/agents/views.py`: `_designer_plan` gives `room_piece` for a room anchor. `app/schemas/agent_brief.py`: `DesignerPlanBrief.room_piece: int | None = None`.
- Test: `tests/unit/test_reference_resolver.py` (or its existing home), `tests/unit/agents/test_after_swap.py`.

**Interfaces:**
- Produces: `class RoomPiece(BaseModel)` with `kind: Literal["room_piece"] = "room_piece"` and `position: int = Field(ge=1)`, docstring `"the new coffee table" - a piece of the room package, by its place in it`. It resolves to the product of card `position` of `group_bundle_cards(state.room_project.bundle_items)`. A missing room gives `ReferenceFailureReason.NO_ROOM`, out of range gives `ROOM_PIECE_OUT_OF_RANGE` (new reasons).
- Produces: `live_plan(state)` returns the plan while its anchor is in the cart **or** is a piece of a room on record not yet in the cart.
- Produces: `cross_sell_advice` refuses `not_a_finished_pick` only when the anchor is neither in the cart nor a piece of the room under way.

- [ ] **Step 1: Write the failing tests**
  - `test_room_piece_resolves_to_its_card_product`.
  - `test_room_piece_out_of_range_is_unresolved`.
  - `test_a_plan_for_a_room_piece_stays_live_while_the_room_is_designed`.
  - `test_a_plan_for_a_room_piece_ends_when_the_piece_is_swapped_out`.
  - `test_cross_sell_advice_plans_for_a_room_piece`.
  - `test_the_brief_names_the_room_piece_a_plan_is_for`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement** the member, its resolution, `live_plan`, the anchor check and the brief field.
- [ ] **Step 4: Run them and see them pass,** plus `uv run pytest tests/unit/test_provider_schema_compatibility.py tests/unit/test_turn_result_contract.py -q`.

### Task 4: The path after a swap

**Files:**
- Modify: `app/agents/team.py`: an `after_swap: bool` graph-state flag and routing in the agent node.
- Test: `tests/unit/agents/test_after_swap.py` (team tests with `ScriptedChatModel`, like `test_after_add.py`).

**Interfaces:**
- Consumes: `swapped_piece`, `planned_after_swap`, `grid_after_swap` (Task 2).
- Routing after any agent's hop, while `can_pass`, a swap was committed and no grid was built:
  - not planned → `next=nora`, `after_swap=True`. Nora runs with `only={"cross_sell_advice", "hand_back"}` and `extra={"plan_what_goes_with": {"room_piece": n}}`; after her hop, `next=salman`.
  - planned → `next=salman`.
  - Salman's hop after a swap, before its grid is built, runs with `only={"what_goes_with", "respond"}` and `extra={"show_what_goes_with": {"room_piece": n}}`.
  - Otherwise unchanged. With no hops left, the agent who was working replies, and no grid is shown.

- [ ] **Step 1: Write the failing tests**
  - `test_a_swap_with_her_plan_goes_straight_to_salman`: Nora swap + advice + respond → handoffs `(NORA, SALMAN)`.
  - `test_a_swap_without_a_plan_asks_nora_to_plan_then_salman`: handoffs `(NORA, NORA, SALMAN)`, and the second Nora hop is offered only `cross_sell_advice` and `hand_back`.
  - `test_a_yes_to_an_over_budget_swap_takes_the_same_path`.
  - `test_no_grid_after_a_revision_or_a_removal` (`revise_room_piece` committed → the reply finishes).
  - `test_with_no_hops_left_the_room_is_replied_to_without_a_grid` (`max_hops=1`).
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement** in `AgentTeam._agent_node`, beside the existing `cross_sell_consultation` handling. The supervisor is never asked.
- [ ] **Step 4: Run them and see them pass,** plus `uv run pytest tests/unit/agents/test_after_add.py tests/unit/agents/test_team.py -q`.

### Task 5: Salman's grid for a room piece, drawn with the room

**Files:**
- Modify: `app/agents/tools/sales.py`: `goes_with_tool`.
- Modify: `app/agents/payloads.py`: `SearchShown.for_room: bool = False`, `SearchShown.room_addition: str | None = None`.
- Modify: `app/agents/screen.py`: room + grid, and `_room_chips(..., finishing: bool = True)`.
- Test: `tests/unit/agents/test_room_chips.py`, `tests/unit/agents/test_after_swap.py`.

**Interfaces:**
- `what_goes_with` with `which` a piece of the room under way (not in the cart):
  - the kinds of every room piece join `cart_kinds`, so none is a tile or a chip;
  - no `another_of_its_kind`;
  - `grid_chips=()`;
  - the payload is `SearchShown(kind_cards=True, for_room=True, ...)`.
  - With `show_kind`, the page's payload is `room_addition=<kind label in the reply's language>`.
- `presentation`: when the screen is a kind grid with `for_room`, and a `RoomShown` came earlier this turn, set `room`, `room_in_cart`, and `choices = _room_chips(room, state, language, finishing=False)`. When the screen is a `SearchShown` with `room_addition`, set `fields["room_addition"]`.

- [ ] **Step 1: Write the failing tests**
  - `test_the_grid_for_a_room_piece_leaves_out_the_rooms_kinds`.
  - `test_the_grid_for_a_room_piece_draws_the_room_beside_it` (both `room` and `kind_cards`, chips exactly Swap a product · Add the room to my cart).
  - `test_with_nothing_to_pair_the_room_keeps_its_three_chips`.
  - `test_a_kind_page_for_a_room_piece_adds_to_the_room` (`room_addition` set).
  - `test_a_kind_page_for_a_cart_pick_still_adds_to_the_cart` (`room_addition is None`).
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and see them pass,** plus `uv run pytest tests/unit/agents -q`.

### Task 6: Prompts, console and docs

**Files:**
- Modify: `app/prompts/agents/v2.py` (`VERSION` `agents/v2.187`):
  - **Nora:** after a swap is in, plan what goes with it for `room_piece` n (`cross_sell_advice`, kinds the room does not hold) and `hand_back` needs_sales to salman. On no, one short line that the room stays as it was, asking nothing, never cheaper options. A piece's options are always shown. The which-piece question names pieces beyond its chips inside the question.
  - **Salman:** after a swap, `what_goes_with` for that room piece, then one or two short sentences: the piece is in, within the (raised) budget, and "These would go nicely with your room". No prices, no card numbers. A kind tile's page names `which` from `designer_plan.room_piece`.
- Modify: `app/prompts/agents/luna_layer.json` / `luna_layer.py` only if its respond note contradicts the above.
- Modify: `frontend/src/components/MessageBubble.tsx`: with both a room and kind cards, the room package first, then the tiles and their chips.
- Modify: `CLAUDE.md` 10.1 (refine: after a swap), 10.3 (the grid also follows a swap), 17 (Salman's `what_goes_with` takes a room piece); `docs/widget-display-contract.md` (`room` and `kind_cards` together; `room_addition`); `docs/known-issues.md` untouched.
- Test: `tests/unit/agents/test_after_swap.py::test_a_kind_tile_after_a_swap_names_the_room_piece` (stale piece → `piece_not_found`); `uv run python -c "from app.prompts.agents.v2 import agent_instructions"` builds for all personas.

- [ ] **Step 1: Write the stale-piece test and see it fail.**
- [ ] **Step 2: Make the prompt, console and doc changes; see the test pass.**
- [ ] **Step 3: `cd frontend && npx tsc --noEmit` clean.**

### Task 7: Gate and live check

- [ ] **Step 1:** `uv run ruff check app tests && uv run ruff format --check app tests && uv run mypy app tests`. Expected: clean.
- [ ] **Step 2:** `uv run pytest tests/unit -q`. Expected: all pass (4,976 before this plan, plus the new ones).
- [ ] **Step 3:** Tell the user, restart backend-v2, then run scenario 10 live on store 21 (scratchpad `sc10_facts.py`):
  - Use this within budget → room + grid + 2 chips;
  - over budget → yes → room + grid;
  - over budget → no → room + 3 chips;
  - tap a tile → its page with Add to room → Add to room → room updated.
- [ ] **Step 4:** A fresh review agent reads the whole diff; show its findings with verdicts before fixing anything.
