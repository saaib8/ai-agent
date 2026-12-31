"""Where the floor plan sent in a chat is kept.

Every Redis command for floor plans is here. The key extends the session's own
key, so a plan is reachable only from the store and chat it was sent in, and a
conversation that moves takes it along. One plan a chat: a new one replaces
it. It lives exactly as long as a session.
"""

from __future__ import annotations

import asyncio

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import SessionSettings
from app.core.exceptions import SessionStoreUnavailableError
from app.core.logging import get_logger
from app.repositories.sessions import session_key
from app.schemas.floor_plan import FloorPlanImage

logger = get_logger(__name__)


def floor_plan_key(store_id: int, session_id: str) -> str:
    """The session key, validated by the session store's own rule, plus the plan."""
    return f"{session_key(store_id, session_id)}:floor_plan"


class FloorPlanStore:
    def __init__(self, client: Redis, settings: SessionSettings) -> None:
        self._client = client
        self._settings = settings

    async def save(self, store_id: int, session_id: str, plan: FloorPlanImage) -> None:
        key = floor_plan_key(store_id, session_id)
        try:
            async with asyncio.timeout(self._settings.operation_timeout_s):
                await self._client.set(key, plan.model_dump_json(), ex=self._settings.ttl_s)
        except TimeoutError as exc:
            raise SessionStoreUnavailableError(dependency="redis") from exc
        except RedisError as exc:
            logger.warning("floor_plan_save_failed", error_type=type(exc).__name__)
            raise SessionStoreUnavailableError(dependency="redis") from exc

    async def load(self, store_id: int, session_id: str, plan_id: str) -> FloorPlanImage | None:
        """The plan, or None when it expired, was replaced or never existed.
        An unreadable value is None too: the remedy is to send it again."""
        key = floor_plan_key(store_id, session_id)
        try:
            async with asyncio.timeout(self._settings.operation_timeout_s):
                raw = await self._client.get(key)
        except TimeoutError as exc:
            raise SessionStoreUnavailableError(dependency="redis") from exc
        except RedisError as exc:
            logger.warning("floor_plan_load_failed", error_type=type(exc).__name__)
            raise SessionStoreUnavailableError(dependency="redis") from exc
        if raw is None:
            return None
        try:
            plan = FloorPlanImage.model_validate_json(raw)
        except ValidationError as exc:
            logger.warning("floor_plan_unreadable", error_count=len(exc.errors()))
            return None
        return plan if plan.plan_id == plan_id else None
