"""What this deployment can be asked to do, for the platform's gateway.

The gateway reads it before sending a request an older deployment would
misread. It authenticates nobody and grants nothing (CLAUDE.md 20.7).
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from app.schemas.catalog_scope import RESTRICTED_CATALOG_CAPABILITY

router = APIRouter(tags=["capabilities"])


class Capabilities(BaseModel):
    model_config = ConfigDict(frozen=True)

    capabilities: tuple[str, ...]


@router.get("/capabilities", response_model=Capabilities)
async def capabilities() -> Capabilities:
    return Capabilities(capabilities=(RESTRICTED_CATALOG_CAPABILITY,))
