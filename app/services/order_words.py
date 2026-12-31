"""The words a client draws around a shopper's order, in the reply's language.

Statuses are the platform's normalised values (`ecommerce_stores/core/types.py`):
each known one is worded here, an unknown one is left for the client to show as
sent. The code card and the two forms are built here too, so a widget keeps no
copy of these words (CLAUDE.md 25, docs/widget-display-contract.md 6.2, 6.4).
Reviewed by a native speaker before Arabic reaches production
(docs/arabic-replies-plan.md 3.4).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from types import MappingProxyType
from typing import Literal

from app.schemas.language import ReplyLanguage
from app.schemas.orders import (
    AddressField,
    NewAddress,
    OrderChange,
    OrderCodePresentation,
    OrderFormField,
    OrderFormPresentation,
    OrderPresentation,
    OrderRequest,
    PendingOrderChange,
)

_EN, _AR = ReplyLanguage.EN, ReplyLanguage.AR

ORDER_STATUS: Mapping[ReplyLanguage, Mapping[str, str]] = MappingProxyType(
    {
        _EN: MappingProxyType(
            {
                "processing": "Processing",
                "on_hold": "On hold",
                "ready_to_ship": "Ready to ship",
                "partly_shipped": "Partly shipped",
                "shipped": "Shipped",
                "delivered": "Delivered",
                "cancelled": "Cancelled",
                "items_removed": "Items removed",
                "return_in_progress": "Return in progress",
                "partly_returned": "Partly returned",
                "returned": "Returned",
            }
        ),
        _AR: MappingProxyType(
            {
                "processing": "قيد التجهيز",
                "on_hold": "معلّق",
                "ready_to_ship": "جاهز للشحن",
                "partly_shipped": "تم شحن جزء منه",
                "shipped": "تم الشحن",
                "delivered": "تم التوصيل",
                "cancelled": "ملغى",
                "items_removed": "أُزيلت منتجات",
                "return_in_progress": "الإرجاع قيد التنفيذ",
                "partly_returned": "تم إرجاع جزء منه",
                "returned": "تم الإرجاع",
            }
        ),
    }
)

PAYMENT_STATUS: Mapping[ReplyLanguage, Mapping[str, str]] = MappingProxyType(
    {
        _EN: MappingProxyType(
            {
                "pending": "Payment pending",
                "partly_paid": "Partly paid",
                "paid": "Paid",
                "partly_refunded": "Partly refunded",
                "refunded": "Refunded",
                "voided": "Payment voided",
            }
        ),
        _AR: MappingProxyType(
            {
                "pending": "الدفع قيد الانتظار",
                "partly_paid": "مدفوع جزئيًا",
                "paid": "مدفوع",
                "partly_refunded": "مسترد جزئيًا",
                "refunded": "مسترد",
                "voided": "أُلغي الدفع",
            }
        ),
    }
)

SHIPMENT_STATUS: Mapping[ReplyLanguage, Mapping[str, str]] = MappingProxyType(
    {
        _EN: MappingProxyType(
            {
                "preparing": "Preparing",
                "shipped": "Shipped",
                "in_transit": "On its way",
                "out_for_delivery": "Out for delivery",
                "attempted_delivery": "Delivery attempted",
                "ready_for_pickup": "Ready for pickup",
                "delivered": "Delivered",
                "failed": "Delivery failed",
                "cancelled": "Cancelled",
            }
        ),
        _AR: MappingProxyType(
            {
                "preparing": "قيد التجهيز",
                "shipped": "تم الشحن",
                "in_transit": "في الطريق",
                "out_for_delivery": "خرج للتوصيل",
                "attempted_delivery": "تمت محاولة التوصيل",
                "ready_for_pickup": "جاهز للاستلام",
                "delivered": "تم التوصيل",
                "failed": "تعذّر التوصيل",
                "cancelled": "ملغى",
            }
        ),
    }
)

_ACTIONS: Mapping[ReplyLanguage, Mapping[str, tuple[str, str]]] = MappingProxyType(
    {
        _EN: MappingProxyType(
            {
                OrderChange.CANCEL: ("Cancel order", "I want to cancel order {number}"),
                OrderChange.CHANGE_ADDRESS: (
                    "Change address",
                    "I want to change the delivery address of order {number}",
                ),
                OrderChange.EDIT: (
                    "Change quantities",
                    "I want to change the quantities in order {number}",
                ),
                OrderChange.RETURN: ("Return items", "I want to return items from order {number}"),
                OrderRequest.DELIVERY_DATE: (
                    "Change delivery date",
                    "I want a different delivery date for order {number}",
                ),
                OrderRequest.DAMAGED: ("Item damaged", "Something in order {number} is damaged"),
                OrderRequest.MISSING: ("Item missing", "Something is missing from order {number}"),
                OrderRequest.WARRANTY_CLAIM: (
                    "Warranty claim",
                    "I want to make a warranty claim on order {number}",
                ),
                OrderRequest.REPLACEMENT_PARTS: (
                    "Spare parts",
                    "I need spare parts for order {number}",
                ),
                OrderRequest.INSTALLATION: (
                    "Book installation",
                    "I want to book installation for order {number}",
                ),
            }
        ),
        _AR: MappingProxyType(
            {
                OrderChange.CANCEL: ("إلغاء الطلب", "أريد إلغاء الطلب {number}"),
                OrderChange.CHANGE_ADDRESS: (
                    "تغيير العنوان",
                    "أريد تغيير عنوان توصيل الطلب {number}",
                ),
                OrderChange.EDIT: ("تعديل الكميات", "أريد تعديل الكميات في الطلب {number}"),
                OrderChange.RETURN: ("إرجاع منتجات", "أريد إرجاع منتجات من الطلب {number}"),
                OrderRequest.DELIVERY_DATE: (
                    "تغيير موعد التوصيل",
                    "أريد موعد توصيل آخر للطلب {number}",
                ),
                OrderRequest.DAMAGED: ("منتج تالف", "يوجد منتج تالف في الطلب {number}"),
                OrderRequest.MISSING: ("منتج ناقص", "يوجد منتج ناقص في الطلب {number}"),
                OrderRequest.WARRANTY_CLAIM: (
                    "مطالبة بالضمان",
                    "أريد تقديم مطالبة بالضمان للطلب {number}",
                ),
                OrderRequest.REPLACEMENT_PARTS: ("قطع غيار", "أحتاج قطع غيار للطلب {number}"),
                OrderRequest.INSTALLATION: ("حجز التركيب", "أريد حجز تركيب للطلب {number}"),
            }
        ),
    }
)
"""What may be done with an order, as a button and the words a tap sends."""

MAX_ACTION_CHIPS = 6

_DELIVERY_ADDRESS = MappingProxyType({_EN: "Delivery address", _AR: "عنوان التوصيل"})

_NEW_ADDRESS = MappingProxyType(
    {
        _EN: ("New delivery address", "New address sent to the store"),
        _AR: ("عنوان التوصيل الجديد", "العنوان الجديد المرسل إلى المتجر"),
    }
)
"""Over the new address on the order card: changed, or only asked for."""

_CODE_CARD = MappingProxyType(
    {
        _EN: ("Enter the code we emailed to {sent_to}", "Confirm", "Cancel"),
        _AR: ("أدخل الرمز الذي أرسلناه إلى {sent_to}", "تأكيد", "إلغاء"),
    }
)

_Format = Literal[
    "text", "country", "region", "phone", "city", "district", "location", "digits", "code"
]

_ADDRESS_FIELDS: Mapping[str, tuple[_Format, int | None]] = MappingProxyType(
    {
        "country_code": ("country", None),
        "region": ("region", None),
        "province_code": ("text", None),
        "city": ("text", None),
        "address1": ("text", None),
        "address2": ("text", None),
        "zip": ("text", None),
        "first_name": ("text", None),
        "last_name": ("text", None),
        "phone": ("phone", None),
        # A Saudi National Address, where the platform takes one whole.
        "short_address": ("code", 8),
        "listed_city": ("city", None),
        "listed_district": ("district", None),
        "street": ("text", None),
        "building_number": ("digits", 4),
        "additional_number": ("digits", 4),
        "postal_code": ("digits", 5),
        "location": ("location", None),
    }
)
"""How each field a platform may ask for is entered, and its exact length."""

_USUAL_ADDRESS: tuple[AddressField, ...] = tuple(
    AddressField(name=name, required=required)
    for name, required in (
        ("country_code", True),
        ("city", True),
        ("address1", True),
        ("address2", False),
        ("zip", False),
        ("first_name", False),
        ("last_name", False),
        ("phone", False),
    )
)
"""Asked where the platform said nothing, or asked for something not known here."""


def _address_fields(
    asked: Sequence[AddressField], words: Mapping[str, str], now: Mapping[str, str]
) -> tuple[OrderFormField, ...]:
    known = all(f.name in _ADDRESS_FIELDS for f in asked if f.required)
    return tuple(
        OrderFormField(
            name=f.name,
            label=words[f.name],
            required=f.required,
            format=_ADDRESS_FIELDS[f.name][0],
            length=_ADDRESS_FIELDS[f.name][1],
            value=_starting_value(f.name, now.get(f.name)),
        )
        for f in (asked if asked and known else _USUAL_ADDRESS)
        if f.name in _ADDRESS_FIELDS
    )


def _starting_value(name: str, value: str | None) -> str | None:
    """`value` for the field `name` to start with, where the field would take
    it as it is: exactly its length, a list's id, never a spot on the map."""
    if not value or len(value) > 255:
        return None
    entered, length = _ADDRESS_FIELDS[name]
    if entered == "location":
        return None
    if entered in ("city", "district"):
        return value if value.isascii() and value.isdigit() else None
    if entered == "digits":
        return value if value.isascii() and value.isdigit() and len(value) == length else None
    if entered == "code":
        return value if value.isascii() and value.isalnum() and len(value) == length else None
    return value


_FORM_WORDS: Mapping[ReplyLanguage, Mapping[str, str]] = MappingProxyType(
    {
        _EN: MappingProxyType(
            {
                "address_title": "New delivery address",
                "first_name": "First name",
                "last_name": "Last name",
                "address1": "Street and number",
                "short_address": "Short address (like RHOA6045)",
                "listed_city": "City",
                "listed_district": "District",
                "postal_code": "Postal code",
                "region": "Region",
                "street": "Street name",
                "building_number": "Building number",
                "additional_number": "Additional number",
                "location": "Location on the map",
                "address2": "Apartment, floor",
                "city": "City",
                "province_code": "Region code",
                "zip": "Postal code",
                "country_code": "Country",
                "phone": "Phone for the courier",
                "address_submit": "Use this address",
                "reply_title": "Where should the store reply?",
                "channel": "Reply on",
                "contact": "Number or email",
                "whatsapp": "WhatsApp",
                "email": "Email",
                "reply_submit": "Send",
                "cancel": "Cancel",
            }
        ),
        _AR: MappingProxyType(
            {
                "address_title": "عنوان التوصيل الجديد",
                "first_name": "الاسم الأول",
                "last_name": "اسم العائلة",
                "address1": "الشارع ورقم المبنى",
                "short_address": "العنوان المختصر (مثل RHOA6045)",
                "listed_city": "المدينة",
                "listed_district": "الحي",
                "postal_code": "الرمز البريدي",
                "region": "المنطقة",
                "street": "اسم الشارع",
                "building_number": "رقم المبنى",
                "additional_number": "الرقم الإضافي",
                "location": "الموقع على الخريطة",
                "address2": "الشقة أو الطابق",
                "city": "المدينة",
                "province_code": "رمز المنطقة",
                "zip": "الرمز البريدي",
                "country_code": "الدولة",
                "phone": "جوال للمندوب",
                "address_submit": "استخدم هذا العنوان",
                "reply_title": "أين يرد عليك المتجر؟",
                "channel": "الرد عبر",
                "contact": "الرقم أو البريد الإلكتروني",
                "whatsapp": "واتساب",
                "email": "البريد الإلكتروني",
                "reply_submit": "إرسال",
                "cancel": "إلغاء",
            }
        ),
    }
)


def _language(language: ReplyLanguage | None) -> ReplyLanguage:
    return language if language in (_EN, _AR) else _EN


def status_label(
    words: Mapping[ReplyLanguage, Mapping[str, str]],
    value: str | None,
    language: ReplyLanguage | None,
) -> str | None:
    """A platform status in the reply's language; None for one it does not name."""
    return words[_language(language)].get(value) if value else None


def order_action_chips(
    order: OrderPresentation,
    language: ReplyLanguage | None,
    leave_out: Collection[str] = (),
) -> tuple[tuple[str, str], ...]:
    """What the platform allows on this order, then the requests its store
    takes: each a label and the words a tap sends. `leave_out` names the
    actions not to offer (a change just made)."""
    words = _ACTIONS[_language(language)]
    offered = (*order.changes_possible_here, *order.requests_to_the_store)
    return tuple(
        (words[action][0], words[action][1].replace("{number}", order.number))
        for action in offered
        if action in words and action not in leave_out
    )[:MAX_ACTION_CHIPS]


_MORE_IN_STOCK: Mapping[ReplyLanguage, tuple[str, str, str]] = MappingProxyType(
    {
        _EN: (
            "Add {more} more",
            "Add {more} more {title}",
            "Yes, add {more} more {title} to order {number}, making it {total}",
        ),
        _AR: (
            "أضف {more}",
            "أضف {more} من {title}",
            "نعم، أضف {more} من {title} إلى الطلب {number} ليصبح العدد {total}",
        ),
    }
)


def more_in_stock_chips(
    lines: Sequence[object], number: str, language: ReplyLanguage | None
) -> tuple[tuple[str, str], ...]:
    """After `not_enough_stock`: a button for each line the store has some more
    of, to add just those; each a label and the words a tap sends. A line with
    none left gets none."""
    one, named, said = _MORE_IN_STOCK[_language(language)]
    offered = [
        line
        for line in lines
        if isinstance(line, Mapping)
        and isinstance(line.get("title"), str)
        and type(line.get("in_order")) is int
        and type(line.get("more_available")) is int
        and line["more_available"] > 0
    ]
    label = one if len(offered) == 1 else named
    return tuple(
        (
            label.format(more=line["more_available"], title=line["title"]),
            said.format(
                more=line["more_available"],
                title=line["title"],
                number=number,
                total=line["in_order"] + line["more_available"],
            ),
        )
        for line in offered
    )[:MAX_ACTION_CHIPS]


def delivery_address_label(language: ReplyLanguage | None) -> str:
    return _DELIVERY_ADDRESS[_language(language)]


def new_address_label(*, made: bool, language: ReplyLanguage | None) -> str:
    done, asked = _NEW_ADDRESS[_language(language)]
    return done if made else asked


def address_line(address: NewAddress) -> str:
    """A new address on one line, as the shopper entered it."""
    national = address.national
    street = address.address1
    if national is not None:
        street = f"{national.building_number} {street}"
    parts = (
        street,
        address.address2,
        f"{address.city} {address.zip}" if address.zip else address.city,
        national.short_address if national is not None else None,
        address.province_code,
        address.country_code.upper(),
    )
    return ", ".join(part.strip() for part in parts if part and part.strip())


def code_card(pending: PendingOrderChange, language: ReplyLanguage | None) -> OrderCodePresentation:
    """The card for the code emailed for the change waiting on it."""
    label, submit, cancel = _CODE_CARD[_language(language)]
    return OrderCodePresentation(
        sent_to=pending.sent_to,
        expires_at=pending.expires_at.isoformat() if pending.expires_at else None,
        label=label.replace("{sent_to}", pending.sent_to),
        submit_label=submit,
        cancel_label=cancel,
    )


def order_form(
    kind: str,
    language: ReplyLanguage | None,
    *,
    asked: Sequence[AddressField] = (),
    now: Mapping[str, str] | None = None,
) -> OrderFormPresentation:
    """The address form - the fields the store's platform asks for, starting
    from where the order goes `now` - or the reply-contact form, its every
    word in the reply's language."""
    words = _FORM_WORDS[_language(language)]
    if kind == "address":
        return OrderFormPresentation(
            kind="address",
            title=words["address_title"],
            fields=_address_fields(asked, words, now or {}),
            submit_label=words["address_submit"],
            cancel_label=words["cancel"],
        )
    return OrderFormPresentation(
        kind="reply_contact",
        title=words["reply_title"],
        fields=(
            OrderFormField(
                name="channel",
                label=words["channel"],
                required=True,
                format="choice",
                choices=(("whatsapp", words["whatsapp"]), ("email", words["email"])),
            ),
            OrderFormField(name="contact", label=words["contact"], required=True),
        ),
        submit_label=words["reply_submit"],
        cancel_label=words["cancel"],
    )
