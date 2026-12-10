"""The words a client draws around a shopper's order, in the reply's language.

Statuses are the platform's normalised values (`ecommerce_stores/core/types.py`):
each known one is worded here, an unknown one is left for the client to show as
sent. The code card and the two forms are built here too, so a widget keeps no
copy of these words (CLAUDE.md 25, docs/widget-display-contract.md 6.2, 6.4).
Reviewed by a native speaker before Arabic reaches production
(docs/arabic-replies-plan.md 3.4).
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Literal

from app.schemas.language import ReplyLanguage
from app.schemas.orders import (
    OrderCodePresentation,
    OrderFormField,
    OrderFormPresentation,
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

_CODE_CARD = MappingProxyType(
    {
        _EN: ("Enter the code we emailed to {sent_to}", "Confirm", "Cancel"),
        _AR: ("أدخل الرمز الذي أرسلناه إلى {sent_to}", "تأكيد", "إلغاء"),
    }
)

_ADDRESS_FIELDS: tuple[tuple[str, bool, Literal["text", "country", "phone"]], ...] = (
    ("first_name", False, "text"),
    ("last_name", False, "text"),
    ("address1", True, "text"),
    ("address2", False, "text"),
    ("city", True, "text"),
    ("province_code", False, "text"),
    ("zip", False, "text"),
    ("country_code", True, "country"),
    ("phone", False, "phone"),
)

_NATIONAL_FIELDS: tuple[
    tuple[str, bool, Literal["text", "city", "district", "location", "digits", "code"], int | None],
    ...,
] = (
    ("short_address", True, "code", 8),
    ("city", True, "city", None),
    ("district", True, "district", None),
    ("street", True, "text", None),
    ("building_number", True, "digits", 4),
    ("additional_number", True, "digits", 4),
    ("zip", True, "digits", 5),
    ("address2", False, "text", None),
    ("location", True, "location", None),
)
"""A Saudi National Address, the short code first: the rest is written beside it."""

_FORM_WORDS: Mapping[ReplyLanguage, Mapping[str, str]] = MappingProxyType(
    {
        _EN: MappingProxyType(
            {
                "address_title": "New delivery address",
                "first_name": "First name",
                "last_name": "Last name",
                "address1": "Street and number",
                "short_address": "Short address (like RHOA6045)",
                "district": "District",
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
                "district": "الحي",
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
    kind: str, language: ReplyLanguage | None, *, national: bool = False
) -> OrderFormPresentation:
    """The address form - a Saudi National Address where the store takes one
    whole - or the reply-contact form, its every word in the reply's language."""
    words = _FORM_WORDS[_language(language)]
    if kind == "address" and national:
        return OrderFormPresentation(
            kind="address",
            title=words["address_title"],
            fields=tuple(
                OrderFormField(
                    name=name, label=words[name], required=required, format=fmt, length=length
                )
                for name, required, fmt, length in _NATIONAL_FIELDS
            ),
            submit_label=words["address_submit"],
            cancel_label=words["cancel"],
        )
    if kind == "address":
        return OrderFormPresentation(
            kind="address",
            title=words["address_title"],
            fields=tuple(
                OrderFormField(name=name, label=words[name], required=required, format=fmt)
                for name, required, fmt in _ADDRESS_FIELDS
            ),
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
