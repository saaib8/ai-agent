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
from app.schemas.orders import ways_in_of

logger = get_logger(__name__)

LOOKUP_PATH = "/ecommerce-stores/orders/lookup/"
MINE_PATH = "/ecommerce-stores/orders/mine/"
CHANGE_PATH = "/ecommerce-stores/orders/changes/"
CHANGE_CONFIRM_PATH = "/ecommerce-stores/orders/changes/confirm/"
TICKET_PATH = "/ecommerce-stores/orders/tickets/"
MAX_STOCK_LINES = 20
"""The most lines a `not_enough_stock` refusal is read for (the backend's MAX_EDIT_ITEMS)."""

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
        code, detail, detail_arabic, ways_in, stock, store_sign_in = refusal
        logger.info("zory_orders_refused", step=step, status=response.status_code, zory_code=code)
        raise OrderRefusedError(
            refusal=code,
            detail=detail,
            detail_arabic=detail_arabic,
            status=response.status_code,
            ways_in=ways_in,
            stock=stock,
            store_sign_in=store_sign_in,
        )


def _json(response: httpx.Response, *, step: str) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise OrdersUnavailableError(step=step, reason="not_json") from exc


def _refusal(
    response: httpx.Response,
) -> (
    tuple[
        str, str | None, str | None, tuple[str, ...] | None, tuple[tuple[str, int, int], ...], bool
    ]
    | None
):
    """The platform's `{code, detail, detail_arabic, ways_in?, lines?, store_sign_in?}`, or None
    for an answer that is not one of its refusals (a proxy's page, a crash)."""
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
    ways = body.get("ways_in")
    return (
        code[:64],
        detail if isinstance(detail, str) else None,
        detail_arabic if isinstance(detail_arabic, str) else None,
        ways_in_of(ways) if isinstance(ways, list) else None,
        _stock_lines(body.get("lines")),
        # Only an explicit false hides it: an older platform never says.
        body.get("store_sign_in") is not False,
    )


def _stock_lines(lines: Any) -> tuple[tuple[str, int, int], ...]:
    """`not_enough_stock`'s `lines` as `(variant_id, in_order, more_available)`;
    a line that is not whole is left out."""
    if not isinstance(lines, list):
        return ()
    kept: list[tuple[str, int, int]] = []
    for line in lines[:MAX_STOCK_LINES]:
        if not isinstance(line, dict):
            continue
        variant, held, more = (
            line.get("variant_id"),
            line.get("in_order"),
            line.get("more_available"),
        )
        if (
            isinstance(variant, str)
            and 0 < len(variant) <= 64
            and type(held) is int
            and type(more) is int
            and held >= 0
            and more >= 0
        ):
            kept.append((variant, held, more))
    return tuple(kept)
