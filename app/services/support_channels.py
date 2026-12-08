"""The store's support channels, as buttons beneath a reply.

Built by the application from the contacts the store's owner set, never by a
model: a link a model wrote could point anywhere. Each channel is one way to
reach the store's own team. A channel that hands the conversation over itself
(a WhatsApp conversation rather than a link to one) is a new
`SupportChannel` and one more builder here; nothing that offers support
changes.
"""

from __future__ import annotations

from collections.abc import Mapping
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


ORDER_ACCESS_LABELS: Mapping[ReplyLanguage, tuple[str, str]] = MappingProxyType(
    {
        ReplyLanguage.EN: ("Sign in to the store", "Verify the phone number used for my order"),
        ReplyLanguage.AR: ("تسجيل الدخول إلى المتجر", "التحقق من رقم الجوال المستخدم في طلبي"),
    }
)


def order_access_for(language: ReplyLanguage = ReplyLanguage.EN) -> OrderAccessPresentation:
    """The card beneath a reply about an order for an anonymous shopper: sign in
    to the store, or verify a phone (CLAUDE.md 38). Built by the application,
    never by a model; the widget handles both ways in itself."""
    sign_in, phone = ORDER_ACCESS_LABELS[language]
    return OrderAccessPresentation(sign_in_label=sign_in, phone_label=phone)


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
                handover=handover,
            )
        )
    if contacts.email is not None:
        channels.append(
            SupportChannelView(
                channel=SupportChannel.EMAIL,
                label=labels[SupportChannel.EMAIL],
                url=f"mailto:{quote(contacts.email, safe='@.+-_')}",
                handover=handover,
            )
        )
    return SupportPresentation(channels=tuple(channels)) if channels else None


__all__ = ["LABELS", "channels_for"]
