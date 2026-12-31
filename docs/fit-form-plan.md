# The fit form

Agreed with the user, 2026-12-29 (behaviour simulator, scenario 01, difference 4).
Built the same day (`agents/v2.162`; the fit answer's card and chips `agents/v2.167`).

## Why

"Check if it fits" used to be a chat question - "What are your room's length and
width?" - answered by typing. The simulator asks it as one small form instead: a
tap for the room, two boxes for the size, and the answer always arrives as two
clean numbers.

## What the shopper sees

Tapping "Check if Warm Taupe fits" (or asking "will it fit?") with no room size
on record: Nora's one-line reply, and beneath it

- **Check if <the product> fits** - the form's title;
- **Which room is it for?** - chips for the rooms the store furnishes, one to
  pick. Left off when the room is known, or the product belongs to one room only
  (a bed is a bedroom's);
- **Your room's size** - length and width in metres, two number boxes, both
  needed for Check fit. No Small / Medium / Large: a fit on "medium" is a guess;
- **Anything about the room? (Optional)** - a box: a door, a window, where it
  goes. No doorway box - only the room's size is asked (known issue 35);
- **Check fit** and **Skip for now**.

Check fit: the room and size are saved, and Nora measures the product against
the room and answers in rough terms. Skip for now: the product's card is shown
again (`product_details`) with one short line, nothing about fit, and the same
three chips as when it fits - Add this to cart, Visualize it in my room, Show
similar products (agreed 2026-12-29, `agents/v2.173`). For a product already in
the cart the three are Go to my cart, Visualize it in my room, Show what goes with
it - a tap on the last is Salman's grid of what goes with it (agreed 2026-12-30,
`agents/v2.179`).

**The answer ends on what to do next, never a question** (agreed 2026-12-29:
"Where would you like the sofa positioned?" must not be asked). Where it would sit
best is her advice, said, not asked. The product's card is shown beside the answer
(`measure_fit` of one product, never over a room being designed), and under it
action chips for that card:

- it fits: **Add this to cart**, **Visualize it in my room**, **Show similar
  products** (agreed 2026-12-29);
- it does not fit: **Sofas that fit my room**, then Check if 1st fits.

Every chip names a card by its place on the list, as the card is numbered, never by
its name: "Warm Taupe" and "Rolled Arm" did not tell the cards apart (agreed
2026-12-29). With the
room's size already known, no form - she measures at once. A product with no
listed size has nothing to measure: she says so.

**No repeats.** After a fit check - done or skipped - no chip offers it again,
and no chip offers to compare when there is nothing on screen to compare with
(the simulator offered "Check if Hana fits" and "Select Hana to compare" after a
skip; agreed 2026-12-29 that it must not).

## How it is built

- `ask_fit_form` (Nora's tool, `app/agents/tools/fit_form.py`): the product by
  its place, refused with `no_listed_size` or `room_size_known`; the product is
  put in focus. Code builds the form (`app/services/fit_form.py`), its words from
  `card_labels` (`fit_form_*`, English and Arabic).
- `presentation.fit_form` (`FitForm`), remembered as `AgentStateV1.fit_form`
  (`FitFormRecord`: the product, the rooms offered, the room known).
- `ChatRequest.fit_form_action` (`FitFormAction`): read back before any agent
  runs (`ChatRuntime.load_session`): the room and size noted as `note_room`
  would, never giving up a room being designed or in the cart. The tap goes
  straight to Nora (`fit_form_answers` / `fit_check_skipped`).
- Widget: docs/widget-display-contract.md 6.1.1.
