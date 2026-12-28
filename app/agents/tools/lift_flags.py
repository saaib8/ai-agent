"""A tool's own flags written inside its `search`, moved back beside it.

Some chat models (gpt-6-luna) put a tool's top-level flags - `earlier_budget`,
`earlier_sizes`, `with_related_types` - inside the `search` object instead of
next to it. The arguments are closed (`extra="forbid"`), so the whole call was
refused and the turn spent its one correction on it: about five seconds, and
sometimes a bare question instead of products.

Only a key that is one of the tool's own fields, and not a field of `search`,
is moved, so nothing the model wrote is lost or reinterpreted. A value already
given beside `search` wins. A model that writes the flags in the right place
(gpt-5.6-sol) sends arguments this never changes.
"""

from __future__ import annotations

import types
import typing
from typing import Any

from pydantic import BaseModel

from app.core.logging import get_logger

logger = get_logger(__name__)

SEARCH = "search"


def lift_misplaced_flags(tool: str, args_model: type[BaseModel], raw: object) -> object:
    """`raw` with the tool's own flags moved out of `search`, or `raw` itself."""
    if not isinstance(raw, dict):
        return raw
    search = raw.get(SEARCH)
    if not isinstance(search, dict):
        return raw
    fields = args_model.model_fields
    field = fields.get(SEARCH)
    inner = _model_of(field.annotation) if field is not None else None
    if inner is None:
        return raw
    misplaced = [
        key for key in search if key != SEARCH and key in fields and key not in inner.model_fields
    ]
    if not misplaced:
        return raw
    # Our own field names, never the model's values (CLAUDE.md 22).
    logger.info("agent_tool_flags_lifted", tool=tool, flags=sorted(misplaced))
    lifted = {key: search[key] for key in misplaced if key not in raw}
    kept = {key: value for key, value in search.items() if key not in misplaced}
    return {**raw, **lifted, SEARCH: kept}


def _model_of(annotation: Any) -> type[BaseModel] | None:
    """The model `search` holds: the annotation itself, or its one model in a union."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    if typing.get_origin(annotation) in (typing.Union, types.UnionType):
        models = [
            arg
            for arg in typing.get_args(annotation)
            if isinstance(arg, type) and issubclass(arg, BaseModel)
        ]
        return models[0] if len(models) == 1 else None
    return None
