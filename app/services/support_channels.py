"""The store's support channels, as buttons beneath a reply.

Built by the application from the contacts the store's owner set, never by a
model: a link a model wrote could point anywhere. Each channel is one way to
reach the store's own team. A channel that hands the conversation over itself
(a WhatsApp conversation rather than a link to one) is a new
`SupportChannel` and one more builder here; nothing that offers support
changes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from urllib.parse import quote

from app.schemas.language import ReplyLanguage
from app.schemas.orders import OrderAccessPresentation
from app.schemas.support import (
    SupportChannel,
    SupportChannelView,
    SupportContacts,
    SupportPresentation,
)

LABELS: Mapping[ReplyLanguage, Mapping[SupportChannel, str]] = MappingProxyType(
    {
        ReplyLanguage.EN: MappingProxyType(
            {SupportChannel.WHATSAPP: "WhatsApp", SupportChannel.EMAIL: "Email"}
        ),
        ReplyLanguage.AR: MappingProxyType(
            {SupportChannel.WHATSAPP: "واتساب", SupportChannel.EMAIL: "البريد الإلكتروني"}
        ),
    }
)
"""Reviewed by a native speaker before Arabic reaches production
(docs/arabic-replies-plan.md 3.4)."""


ORDER_ACCESS_LABELS: Mapping[ReplyLanguage, tuple[str, str, str]] = MappingProxyType(
    {
        ReplyLanguage.EN: (
            "Sign in to the store",
            "Verify the email used for my order",
            "Verify the phone number used for my order",
        ),
        ReplyLanguage.AR: (
            "تسجيل الدخول إلى المتجر",
            "التحقق من البريد الإلكتروني المستخدم في طلبي",
            "التحقق من رقم الجوال المستخدم في طلبي",
        ),
    }
)


# "Try again" and "Contact the store", offered first once searches found nothing.
NOTHING_FOUND_LABELS: Mapping[ReplyLanguage, tuple[str, str]] = MappingProxyType(
    {
        ReplyLanguage.EN: ("Try again", "Contact the store"),
        ReplyLanguage.AR: ("حاول مرة أخرى", "تواصل مع المتجر"),
    }
)


def order_access_for(
    language: ReplyLanguage = ReplyLanguage.EN,
    ways_in: Sequence[str] | None = None,
    *,
    then_store: bool = False,
) -> OrderAccessPresentation | None:
    """The card beneath a reply about an order with nothing proved (CLAUDE.md
    38): sign in to the store (`"sign_in"` in `ways_in` - the caller adds it
    only for a shopper who has proved nothing yet, never for one already
    signed in or phone-verified), or verify the email or the phone the order
    was placed with - only the ways this store's platform finds orders by
    (`ways_in`; None, email and phone both). None when there is none. Built by
    the application, never by a model; the widget handles signing in and
    verifying itself."""
    sign_in, email, phone = ORDER_ACCESS_LABELS[language]
    ways = ("email", "phone") if ways_in is None else tuple(ways_in)
    if not ways:
        return None
    try_again, contact_store = NOTHING_FOUND_LABELS[language] if then_store else (None, None)
    return OrderAccessPresentation(
        sign_in_label=sign_in if "sign_in" in ways else None,
        email_label=email if "email" in ways else None,
        phone_label=phone if "phone" in ways else None,
        try_again_label=try_again,
        contact_store_label=contact_store,
    )


def channels_for(
    contacts: SupportContacts,
    language: ReplyLanguage = ReplyLanguage.EN,
    *,
    handover: bool = False,
) -> SupportPresentation | None:
    """The buttons for every contact the store set, WhatsApp first; None for none.

    `handover` marks every button as one the platform can send the shopper's
    request on; the link stays beside it.
    """
    labels = LABELS[language]
    channels: list[SupportChannelView] = []
    if contacts.whatsapp is not None:
        channels.append(
            SupportChannelView(
                channel=SupportChannel.WHATSAPP,
                label=labels[SupportChannel.WHATSAPP],
                url=f"https://wa.me/{contacts.whatsapp}",
                shows=f"+{contacts.whatsapp}",
                handover=handover,
            )
        )
    if contacts.email is not None:
        channels.append(
            SupportChannelView(
                channel=SupportChannel.EMAIL,
                label=labels[SupportChannel.EMAIL],
                url=f"mailto:{quote(contacts.email, safe='@.+-_')}",
                shows=contacts.email,
                handover=handover,
            )
        )
    return SupportPresentation(channels=tuple(channels)) if channels else None


__all__ = ["LABELS", "channels_for"]
