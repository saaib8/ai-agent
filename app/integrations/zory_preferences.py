"""The main platform's store of a shopper's cross-store preferences.

Zory keeps one row per person - a widget visitor who proved their email. A
read and a forget are the shopper's own: their widget token, forwarded by the
gateway with the chat turn, decides who they are. A read answers with a signed
`person_ref` naming that row, and saves are made later, for many people at
once, by that reference - Zory checks its signature, so a reference cannot be
made up for anyone else. No shopper's token is ever kept, and this service
never sees an email. The token is never logged.

Every call is a convenience: a failure is logged and answered as "nothing",
so a chat turn never waits on, or fails because of, this store.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

import httpx

from app.core.logging import get_logger
from app.schemas.furniture_finder import ShopperCredentials

logger = get_logger(__name__)

PREFERENCES_PATH = "/api/widgets/preferences/"
SAVE_MANY_PATH = "/api/shopper-preferences/save-many/"

WIDGET_KEY_HEADER = "X-Zory-Widget-Key"
WIDGET_STORE_HEADER = "X-Zory-Widget-Store-Id"
ORIGIN_HEADER = "Origin"

PERSON_REF = re.compile(r"\A[0-9]{1,19}:[A-Za-z0-9_-]{1,100}\Z")
"""What a reference from Zory looks like: its row and signature. Anything else
is not kept, so it can never shape a Redis key."""

SaveOutcome = Literal["saved", "unchanged", "forgotten_since_read", "gone", "invalid"]
"""How Zory answered one person's save. All but no answer at all are final."""
SAVE_OUTCOMES: frozenset[str] = frozenset(
    {"saved", "unchanged", "forgotten_since_read", "gone", "invalid"}
)


@dataclass(frozen=True, slots=True)
class KeptPreferences:
    """What Zory keeps for the shopper: whether they qualify at all, each kept
    section's value by name, when they last asked to be forgotten, the time of
    this read - both on Zory's clock; the forget is also compared with when a
    store's record says each thing was said, the two servers' clocks kept in
    step by the network time service - and the reference later saves name
    them by."""

    eligible: bool
    sections: dict[str, Any] = field(default_factory=dict)
    section_times: dict[str, datetime] = field(default_factory=dict)
    """When each section was last changed - stamped by the store that saved it,
    on this service's clock, so it compares with what a store's record says
    of each thing. A section sent without a readable time has none here."""
    forgotten_at: datetime | None = None
    read_at: str | None = None
    person_ref: str | None = None


@dataclass(frozen=True, slots=True)
class PersonSave:
    """One person's sections for a save-many: each `{"value", "at"}`."""

    person_ref: str
    read_at: str
    sections: dict[str, dict[str, Any]]


class ZoryPreferencesClient:
    """Adapter over Zory's preferences routes. One HTTP client per process."""

    def __init__(
        self,
        base_url: str,
        timeout_s: float,
        *,
        flush_timeout_s: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """`transport` replaces the network in tests; production passes none."""
        self._flush_timeout_s = flush_timeout_s
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_s),
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def read(self, shopper: ShopperCredentials) -> KeptPreferences | None:
        """The shopper's kept sections, or None when Zory could not be asked."""
        body = await self._call("GET", PREFERENCES_PATH, _headers(shopper), step="read")
        if body is None:
            return None
        if not body.get("eligible"):
            return KeptPreferences(eligible=False)
        sections = body.get("sections")
        kept = {
            name: section
            for name, section in (sections.items() if isinstance(sections, dict) else ())
            if isinstance(name, str) and isinstance(section, dict) and "value" in section
        }
        times = {name: _time(section.get("at")) for name, section in kept.items()}
        read_at = body.get("read_at")
        ref = body.get("person_ref")
        return KeptPreferences(
            eligible=True,
            sections={name: section["value"] for name, section in kept.items()},
            section_times={name: at for name, at in times.items() if at is not None},
            forgotten_at=_time(body.get("forgotten_at")),
            read_at=read_at if _time(read_at) is not None else None,
            person_ref=ref if isinstance(ref, str) and PERSON_REF.match(ref) else None,
        )

    async def forget(self, shopper: ShopperCredentials) -> datetime | None:
        """Delete everything kept about the shopper, for every store. When Zory
        recorded the ask, on its clock; None when it did not answer."""
        body = await self._call("DELETE", PREFERENCES_PATH, _headers(shopper), step="forget")
        return _time(body.get("forgotten_at")) if body is not None else None

    async def save_many(self, people: list[PersonSave]) -> dict[str, SaveOutcome] | None:
        """Save many people in one request; each one's outcome by reference.
        None when Zory did not answer - nothing is known to be saved then."""
        payload = {
            "people": [
                {"person_ref": p.person_ref, "read_at": p.read_at, "sections": p.sections}
                for p in people
            ]
        }
        headers = {"Accept": "application/json"}
        body = await self._call(
            "POST",
            SAVE_MANY_PATH,
            headers,
            step="save_many",
            json=payload,
            timeout_s=self._flush_timeout_s,
        )
        results = body.get("results") if body is not None else None
        if not isinstance(results, dict):
            return None
        return {
            ref: outcome
            for ref, outcome in results.items()
            if isinstance(ref, str) and outcome in SAVE_OUTCOMES
        }

    async def _call(
        self,
        method: str,
        path: str,
        headers: dict[str, str],
        *,
        step: str,
        json: Any = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any] | None:
        try:
            response = await self._client.request(
                method,
                path,
                headers=headers,
                json=json,
                timeout=httpx.Timeout(timeout_s)
                if timeout_s is not None
                else httpx.USE_CLIENT_DEFAULT,
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "shopper_preferences_unavailable", step=step, error_type=type(exc).__name__
            )
            return None
        if response.status_code != httpx.codes.OK:
            logger.warning("shopper_preferences_refused", step=step, status=response.status_code)
            return None
        try:
            body = response.json()
        except ValueError:
            logger.warning("shopper_preferences_unreadable", step=step)
            return None
        return body if isinstance(body, dict) else None


def _time(raw: Any) -> datetime | None:
    """An ISO time with a zone, or None: a time Zory did not send, or sent
    unreadable, compares as nothing rather than as a guess."""
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _headers(shopper: ShopperCredentials) -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {shopper.token.get_secret_value()}",
    }
    if shopper.widget_key:
        headers[WIDGET_KEY_HEADER] = shopper.widget_key
    if shopper.store_public_id:
        headers[WIDGET_STORE_HEADER] = shopper.store_public_id
    if shopper.origin:
        headers[ORIGIN_HEADER] = shopper.origin
    return headers
