"""The words a client draws around products, in the reply's language.

A store's widget, like the console, shows these instead of its own English:
the buttons on a product card, the picks tray, the compare bar, a catalogue
tile, Browse Catalogue's screens, a room package, the card of questions, the
comparison table, a picture of the room, and the customer's own message after a
tap. Display only - a tap still
sends the same structured action, so a translated button can never change what
it does.

A label naming something carries a placeholder the client fills: `{name}` (a
product's display name, a room piece's kind or a chip's label), `{names}` (several
names joined with `list_separator` and `list_and`), `{count}` (how many), `{max}`
(a limit), `{price}` (a worded price from `display`), `{number}` (an option's
position), `{view}` (a camera view's `view_*` name), `{pieces}` (`pieces_one` or
`pieces_many`), `{size}`, `{style}` and `{room}` (a room's size, style and type),
`{min}`, `{page}`, `{pages}`, and the fit check's `{covered}`, `{floor}`,
`{percent}`, `{aim}` and `{length}`.
An Arabic label may leave out a placeholder its English has - the customer's own
Arabic message names no product, as the card beside it already does - but never
adds one.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class CardLabels(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # ── a product card ──────────────────────────────────────────────────────
    select: str
    selected: str
    more_like_this: str
    visualize_in_environment: str
    """The card button that stages this product in an imagined room."""
    not_this_one: str
    compare: str
    view_product: str
    like: str
    liked: str
    like_product: str
    """"Like {name}", for a screen reader."""
    unlike_product: str
    widened: str
    """The badge on a card found only after the search was widened."""
    your_pick: str
    """The heading on the product just picked, above what goes with it."""
    show_different_options: str

    # ── comparing ───────────────────────────────────────────────────────────
    compare_same_kind: str
    """Why a card of another kind cannot be checked."""
    compare_limit: str
    """"Up to {max} products at a time - uncheck one first"."""
    card_sku: str
    """The store's product code on a card: "SKU {sku}"."""
    compare_title: str
    compare_count: str
    """"Compare {count}"."""
    compare_need_two: str
    compare_one_more: str
    stop_comparing: str
    """"Stop comparing {name}"."""
    clear: str

    # ── the cart (the picks tray, CLAUDE.md 36) ─────────────────────────────
    your_picks: str
    """"Your cart ({count})"."""
    goes_with: str
    what_goes_with: str
    what_goes_with_product: str
    """"What goes with {name}"."""
    remove_pick: str
    """"Remove {name} from your cart"."""
    focused_pick: str
    cart_total: str
    """"Total {price}" - what the cart comes to, from `cart.totals`."""
    cart_empty: str
    quantity: str
    increase_quantity: str
    """"One more {name}", for a screen reader."""
    decrease_quantity: str
    """"One fewer {name}", for a screen reader."""
    quantity_limit: str
    """"Up to {max} of one product"."""
    add_all_to_cart: str
    """"Add all to cart · {price}" - a room package's or a seating
    combination's button, with what the pieces being bought come to."""
    go_to_cart: str
    """Opens the store's own cart, where checkout happens."""
    offer_add: str
    """The yes chip under "Shall I add it to your cart?"."""
    offer_not_now: str

    # ── a catalogue tile ────────────────────────────────────────────────────
    add: str
    view: str
    show_more: str
    """The button under a chat search's cards revealing the next few."""
    show_similar: str
    """Once every card shows: the next page of the same search."""
    show_different: str
    """Once every card shows: Sara asks what they would like to change."""
    room_limit: str
    """"A room can show up to {max} products"."""

    # ── a room package ──────────────────────────────────────────────────────
    room_package: str
    your_seating: str
    """The heading on the seating combination the customer chose."""
    seating_option: str
    """"Seating option {number}"."""
    choose_this: str
    not_this_option: str
    more_options: str
    status_complete: str
    status_partial: str
    status_infeasible: str
    locked: str
    already_owned: str
    swap: str
    swap_piece: str
    """"Swap the {name}" - the piece's kind, for a screen reader."""
    remove: str
    remove_piece: str
    """"Remove the {name}" - the piece's kind, for a screen reader."""
    each: str
    """"{price} ea" - one piece's price beside the line's."""
    new_spend: str
    budget_up_to: str
    """"Budget ≤ {price}"."""
    budget_under: str
    """"Budget < {price}" - a ceiling the total must stay below."""
    within_budget: str
    over_budget: str
    total_mixed_units: str
    """No total: the pieces are priced in more than one currency."""
    total_nothing_priced: str
    """No total: nothing in the room is being bought."""
    # ── the order card ──────────────────────────────────────────────────────
    order: str
    """"Order" - the card's heading beside the number."""
    order_shipment: str
    order_delivered_on: str
    """"Delivered {date}"."""
    order_expected_on: str
    """"Expected {date}" - only where the carrier gave a date."""
    order_shipped_on: str
    """"Shipped {date}"."""
    order_refunded: str
    """"Refunded {amount}"."""
    order_warranty_until: str
    """"Warranty until {date}"."""
    order_no_longer_sold: str
    order_quantity: str
    """"x {count}"."""
    camera_view: str
    view_corner: str
    view_eye_level: str
    view_isometric: str
    view_top_down: str
    visualize: str
    upload_room_photo: str
    place_in_my_room: str
    change_photo: str

    # ── the card of questions ───────────────────────────────────────────────
    narrow_down: str
    quick_taps: str
    narrow_these_down: str
    up_to: str
    """"up to {count}" - how many choices a question takes."""
    cancel: str
    anything_else: str
    remove_chip: str
    """"Remove {name}" - a chip in the brief bar, for a screen reader."""
    choice_or: str
    """" or " - between a question's choices in the message the card sends."""

    # ── the comparison table ────────────────────────────────────────────────
    comparison_heading: str
    comparison_field: str
    field_price: str
    field_commerce_subcategory: str
    field_seating_capacity: str
    field_main_color: str
    field_styles: str
    field_length: str
    field_overall_width: str
    field_depth: str
    field_height: str
    field_main_material: str
    field_rating: str
    field_weight: str
    field_warranty: str
    field_discount: str
    """A row's name is `field_` + its `field`, for every comparison field."""
    comparison_different: str
    comparison_same: str
    listed_dimensions: str
    listed_caveat: str
    not_listed: str
    not_listed_title: str

    # ── reply chips ─────────────────────────────────────────────────────────
    quick_reply: str
    goes_well_with_it: str
    also_goes_well_with_it: str

    # ── a picture of the room ───────────────────────────────────────────────
    render_title: str
    render_view: str
    """"{view} view" - the camera the picture was taken from."""
    render_outdated: str
    full_screen: str
    open_full_screen: str
    close: str
    download: str
    edit_selection: str
    render_again: str
    try_this_view: str
    render_alt_furnished: str
    render_alt_view: str
    room_visualisation: str

    # ── the customer's own message after a tap ──────────────────────────────
    # What a button puts on the customer's side of the conversation and sends
    # as the message, beside the structured action the backend acts on.
    say_like: str
    say_not_this_one: str
    say_what_goes_with: str
    say_more_like: str
    say_compare: str
    say_without: str
    say_take_option: str
    say_added_to_cart: str
    """"I've added the {name} to my cart" - the message after "Add to cart"."""
    say_add_all_to_cart: str
    say_add_it_to_cart: str
    """The message the yes chip under an offer to add a piece records."""
    say_not_option: str
    say_more_seating: str
    say_other_options: str
    design_my_room: str
    """"Design my room around it" - the chip beside a grid of kinds after an add,
    when the piece can start a room. What it says names the room where a fact
    knows it (`say_design_named_room`, `say_design_room_around`,
    `say_design_a_room`)."""
    visualize_piece: str
    """"Visualize the {name} in my room" - the chip beside a grid of kinds that
    draws the piece just added in a room, where pictures are set up."""
    say_visualize_piece: str
    shop_another_product: str
    """"Shop another product" - beside every grid of kinds."""
    say_shop_another_product: str
    go_to_my_cart: str
    """"Go to my cart" - beside every grid of kinds, and beside a picture of a
    piece already in the cart."""
    say_go_to_my_cart: str
    explore_matching_items: str
    """"Explore matching items" - beside a picture of a piece already in the
    cart: what goes with it. What it says is `say_what_goes_with`."""
    another_kind: str
    """"Another {name}" - no longer drawn beside a grid of kinds (2026-12-29);
    kept for older widgets, like the labels below it up to `say_visualize_cart`."""
    say_another_kind: str
    design_named_room: str
    """"Design the {room}" - the chip beside a grid of kinds when the piece's
    room is known."""
    say_design_named_room: str
    design_room_around: str
    """"Design a room around it" - the same chip while its room is not known:
    the designer asks which room first."""
    say_design_room_around: str
    design_a_room: str
    """"Design a room" - the chip beside a grid of kinds when the cart holds
    pieces of different or unknown rooms (a bed and a sofa): the designer
    asks which room first."""
    say_design_a_room: str
    visualize_named_room: str
    """"Visualize the {room}" - the chip beside a grid of kinds that draws the
    cart's room as it is now, when the piece's room is known."""
    say_visualize_named_room: str
    visualize_cart: str
    """"Visualize my cart" - the same chip while the room is not known: Sara
    asks which room first."""
    say_visualize_cart: str
    say_remove_piece: str
    """The message a room piece's Remove button records."""
    add_to_room: str
    """A finishing touch's card button, while the room is designed."""
    say_add_to_room: str
    """"Add this {name} to my room" - the message "Add to room" records."""
    use_this_piece: str
    """"Use this {name}" - a card's button among a room piece's options: the
    swap into the room in that piece's place, never the cart. {name} is the
    card's kind."""
    choose_replacement: str
    """The line above a room piece's options: tap "Use this" on the one they
    like and the room is rebuilt around it. {name} is the piece's kind."""
    room_in_cart: str
    """The room package's tag once the room is in their cart - a record of how
    it was designed, no longer edited. Also a piece's tag on a room still being
    designed, when the cart already holds it."""
    swap_a_product: str
    """"Swap a product" - beside a designed room (docs/room-one-form-plan.md):
    the designer asks which piece."""
    say_swap_a_product: str
    add_finishing_pieces: str
    """"Add finishing pieces" - beside a designed room, even with its budget used."""
    say_add_finishing_pieces: str
    add_remaining_products: str
    """"Add remaining products" - beside a designed room when a piece of it is
    already in the cart; `add_room_to_my_cart` when none is."""
    say_add_remaining_products: str
    add_room_to_my_cart: str
    say_add_room_to_my_cart: str
    design_another_room: str
    """"Design another room" - after a room goes into the cart."""
    say_design_another_room: str
    say_use_option: str
    say_visualize_room: str
    say_visualize_in_room: str
    """The customer's side of tapping "Visualize in environment" on a card."""
    say_place_room: str
    say_place_selection: str
    say_visualize_selection: str
    say_show_selection: str
    say_show_selection_in_room: str
    pieces_one: str
    pieces_many: str

    # ── lists ───────────────────────────────────────────────────────────────
    list_separator: str
    list_and: str

    # ── Browse Catalogue ────────────────────────────────────────────────────
    catalog_title: str
    close_catalogue: str
    step_pick: str
    step_room: str
    try_again: str
    loading_catalogue: str
    back_to_products: str
    nothing_picked: str
    products_one: str
    products_many: str
    catalog_max_products: str
    catalog_total: str
    """"Total {price}" - the selection's sum with `price.currency_label`."""
    visualize_room: str
    render_unavailable: str
    waiting_for_reply: str
    sort_label: str
    sort_featured: str
    sort_price_asc: str
    sort_price_desc: str
    search_placeholder: str
    search_products: str
    clear_search: str
    filter_category: str
    filter_type: str
    filter_colour: str
    filter_style: str
    all_categories: str
    all_types: str
    any_colour: str
    any_style: str
    min_price: str
    max_price: str
    min_short: str
    max_short: str
    clear_filters: str
    no_matches: str
    catalog_page: str
    previous_page: str
    next_page: str
    size_error: str
    room_where: str
    room_where_aria: str
    room_setup: str
    room_my_photo: str
    room_kind: str
    room_kind_aria: str
    room_size: str
    room_size_optional: str
    room_length: str
    room_width: str
    room_view: str
    in_the_room: str
    upload_room_photo_long: str
    room_photo_note: str
    fit_enter_size: str
    fit_over: str
    fit_crowded: str
    fit_ok: str
    fit_coverage: str
    fit_aim: str
    fit_crowded_note: str
    fit_over_note: str
    fit_too_big: str
    fit_uncounted_one: str
    fit_uncounted_many: str
    fit_not_counted: str
    quantity_of: str
    one_fewer: str
    one_more: str
    at_most_per_product: str

    # ── the room form (docs/room-form-plan.md) ──────────────────────────────
    room_form_intro: str
    """Nora's one line beside the form."""
    room_form_budget: str
    room_form_budget_box: str
    room_form_size: str
    """"Room dimensions" - the length and width boxes, no chips."""
    room_form_length: str
    room_form_width: str
    room_form_metres: str
    """The unit beside the size boxes."""
    room_form_seats: str
    """"How many people usually sit there?" - a living or dining room's."""
    room_form_purpose: str
    """"What is it mostly for?" - a living room's."""
    room_form_purpose_family: str
    room_form_purpose_hosting: str
    room_form_purpose_reading: str
    room_form_purpose_children: str
    room_form_colours: str
    room_form_style: str
    room_form_look_box: str
    room_form_you_decide: str
    room_form_note: str
    """The form's last box: anything else, in their own words (optional)."""
    room_form_note_box: str
    room_form_up_to: str
    """"Up to {max}", beside a question where several may be chosen."""
    room_form_submit: str
    room_form_budget_needed: str
    """Under the budget when Design it is tapped without one."""
    room_form_sent: str
    """The shopper's own message after they send the form."""
    room_form_no_preference: str
    """The sent form's line when nothing on it was chosen - only about the
    form's own questions, so it never reads as "skip the rest"."""

    # ── the fit form (docs/fit-form-plan.md) ────────────────────────────────
    fit_form_title: str
    """"Check if {name} fits"."""
    fit_form_room: str
    fit_form_size: str
    fit_form_note: str
    fit_form_note_box: str
    fit_form_submit: str
    fit_form_skip: str
    fit_form_size_needed: str
    """Under the size when Check fit is tapped without both sides."""
    fit_form_sent: str
    """The shopper's own message after Check fit."""
    fit_form_skipped: str
    """The shopper's own message after Skip for now."""

    # ── the product form (docs/product-form-plan.md) ────────────────────────
    product_form_budget: str
    product_form_budget_hint: str
    """"In this store: {from} to {to} {unit}" - the kind's real prices."""
    product_form_up_to: str
    """The word beside the budget's one box."""
    product_form_size: str
    product_form_size_hint: str
    """"In this store: {from} to {to} cm {side}"."""
    product_form_side_wide: str
    product_form_side_long: str
    product_form_side_deep: str
    product_form_from: str
    product_form_to: str
    product_form_cm: str
    product_form_colours: str
    product_form_colours_box: str
    product_form_styles: str
    product_form_styles_box: str
    product_form_materials: str
    product_form_materials_box: str
    """Asks how they will use it: most shoppers do not know materials."""
    product_form_seats: str
    product_form_seats_box: str
    product_form_shape: str
    """A sofa's type question: one of a straight sofa, a sectional, a single
    seater or a chaise lounge - the last three named as the vocabulary names
    their types."""
    product_form_shape_straight: str
    product_form_kind: str
    product_form_kind_box: str
    product_form_pick_any: str
    """Beside a question where several may be chosen."""
    product_form_note: str
    """The form's last section: anything else, in their own words, optional."""
    product_form_note_box: str
    product_form_submit: str
    """The one button, "Show me {kind} options"."""
    product_form_sent: str
    """The shopper's own message after they send the form."""
