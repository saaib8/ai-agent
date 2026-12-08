"""The main platform's order endpoints, as this service calls them.

Zory owns the orders: it reads them live from the store's own platform, sends
and checks the codes, and puts requests in front of the store's team. This
module is the only place that knows its paths, its wire shapes and its headers,
and no caller ever sees a transport exception: an outage becomes
`OrdersUnavailableError`, and a refusal the platform worded becomes
`OrderRefusedError` with the platform's own code, for the tool to word.

Every call runs as the shopper - the widget session the gateway forwarded on
the turn. There is no local stand-in: without one nothing is called
(CLAUDE.md 38). The token is passed on and never logged.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.core.config import StoreOrdersSettings
from app.core.exceptions import OrderRefusedError, OrdersUnavailableError
from app.core.logging import get_logger
from app.integrations.zory_finder import shopper_headers
from app.schemas.furniture_finder import ShopperCredentials

logger = get_logger(__name__)

LOOKUP_PATH = "/ecommerce-stores/orders/lookup/"
MINE_PATH = "/ecommerce-stores/orders/mine/"
PHONE_CHALLENGE_PATH = "/ecommerce-stores/orders/phone/challenge/"
PHONE_VERIFY_PATH = "/ecommerce-stores/orders/phone/verify/"
CHANGE_PATH = "/ecommerce-stores/orders/changes/"
CHANGE_CONFIRM_PATH = "/ecommerce-stores/orders/changes/confirm/"
TICKET_PATH = "/ecommerce-stores/orders/tickets/"

JsonObject = dict[str, Any]


class ZoryOrdersClient:
    """Adapter over the platform's order endpoints. One HTTP client per process."""

    def __init__(
        self,
        settings: StoreOrdersSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """`transport` replaces the network in tests; production passes none."""
        self._client = httpx.AsyncClient(
            base_url=settings.zory_base_url.rstrip("/"),
            timeout=httpx.Timeout(settings.timeout_s, connect=10.0),
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def lookup(
        self, shopper: ShopperCredentials, *, order_number: str, contact: str | None
    ) -> JsonObject:
        """`{order, can, support}`; `contact` may be left out by a proved shopper."""
        body: JsonObject = {"order_number": order_number}
        if contact:
            body["contact"] = contact
        return await self._post(LOOKUP_PATH, shopper, body, step="lookup")

    async def mine(self, shopper: ShopperCredentials) -> JsonObject:
        """`{orders: [{number, last_seen}]}`: the orders they proved before."""
        return await self._post(MINE_PATH, shopper, {}, step="mine")

    async def phone_challenge(self, shopper: ShopperCredentials, *, phone: str) -> JsonObject:
        """`{challenge_id, sent_to, expires_at}`: a code sent to the phone."""
        return await self._post(PHONE_CHALLENGE_PATH, shopper, {"phone": phone}, step="phone")

    async def phone_verify(
        self, shopper: ShopperCredentials, *, challenge_id: str, code: str
    ) -> JsonObject:
        """`{orders, phone_verified}`: the orders placed with the proved phone."""
        return await self._post(
            PHONE_VERIFY_PATH,
            shopper,
            {"challenge_id": challenge_id, "code": code},
            step="phone_verify",
        )

    async def start_change(self, shopper: ShopperCredentials, body: JsonObject) -> JsonObject:
        """`{request_id, change, order_number, sent_to, expires_at, price?}`."""
        return await self._post(CHANGE_PATH, shopper, body, step="change")

    async def confirm_change(
        self, shopper: ShopperCredentials, *, request_id: str, code: str
    ) -> JsonObject:
        """`{change, order_number, done, price?, status?}`."""
        return await self._post(
            CHANGE_CONFIRM_PATH,
            shopper,
            {"request_id": request_id, "code": code},
            step="confirm",
        )

    async def ticket(self, shopper: ShopperCredentials, body: JsonObject) -> JsonObject:
        """`{sent, kind, order_number, channel, message, message_arabic, fallback_url?}`."""
        return await self._post(TICKET_PATH, shopper, body, step="ticket")

    async def _post(
        self, path: str, shopper: ShopperCredentials, body: JsonObject, *, step: str
    ) -> JsonObject:
        try:
            response = await self._client.post(path, json=body, headers=shopper_headers(shopper))
        except httpx.HTTPError as exc:
            logger.warning("zory_orders_unreachable", step=step, error_type=type(exc).__name__)
            raise OrdersUnavailableError(step=step, reason="unreachable") from exc
        if response.status_code < 400:
            answer = _json(response, step=step)
            if not isinstance(answer, dict):
                raise OrdersUnavailableError(step=step, reason="not_an_object")
            return answer
        refusal = _refusal(response)
        if refusal is None:
            logger.warning("zory_orders_failed", step=step, status=response.status_code)
            raise OrdersUnavailableError(step=step, reason=f"status_{response.status_code}")
        code, detail, detail_arabic = refusal
        logger.info("zory_orders_refused", step=step, status=response.status_code, zory_code=code)
        raise OrderRefusedError(
            refusal=code, detail=detail, detail_arabic=detail_arabic, status=response.status_code
        )


def _json(response: httpx.Response, *, step: str) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise OrdersUnavailableError(step=step, reason="not_json") from exc


def _refusal(response: httpx.Response) -> tuple[str, str | None, str | None] | None:
    """The platform's `{code, detail, detail_arabic}`, or None for an answer
    that is not one of its refusals (a proxy's page, a crash)."""
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    code = body.get("code")
    if not isinstance(code, str) or not code:
        return None
    detail = body.get("detail")
    detail_arabic = body.get("detail_arabic")
    return (
        code[:64],
        detail if isinstance(detail, str) else None,
        detail_arabic if isinstance(detail_arabic, str) else None,
    )
