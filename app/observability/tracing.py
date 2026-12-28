"""LangSmith tracing, with the conversation kept out of it (CLAUDE.md 22).

LangSmith shows each turn as a tree of steps - the chat graph, the agents'
graph, every model call and every tool - with its time, model and tokens. Left
to its defaults it would also store every prompt, message and reply on
LangSmith's servers. Here nothing of the conversation leaves the process, and
that is decided in code rather than by a setting:

* every step's inputs and outputs are dropped before they are sent;
* of a step's metadata only the keys in `SAFE_METADATA`, our own `zory_` keys
  and the token counts are kept, and only short scalar values (`safe_only`);
* an error is sent as its type alone: its message and traceback can quote what
  the customer said or what a provider sent back (`error_type`);
* what LangSmith's own hiding does not reach is taken out too (`HidingClient`):
  a model's serialized description, its call settings beyond the model's name
  and scalar settings, and anything an event carries beyond its name and time.

`tests/unit/test_tracing.py` runs a real turn through the real client and
fails if any of the conversation would be sent.

Tracing is switched on or off for the whole process at startup, so a
`LANGSMITH_TRACING` variable in the environment can never send traces through
LangSmith's own default client, which hides nothing.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from typing import Any, Literal

from langsmith import Client, tracing_context
from langsmith import trace as langsmith_step
from langsmith.run_trees import RunTree
from langsmith.run_trees import configure as configure_langsmith
from langsmith.utils import tracing_is_enabled

from app.core.config import LangSmithSettings, Settings
from app.core.logging import current_trace_id, get_logger
from app.prompts.agents import luna_layer
from app.prompts.agents.v2 import VERSION as PROMPT_VERSION

logger = get_logger(__name__)

TURN_STEP = "chat_turn"
"""The name of each turn's root step."""

TEAM_STEP = "agent_team"
"""The name of the agents' graph inside a turn."""

OUR_KEYS = "zory_"
"""Metadata this service adds starts with this, so it is told apart from the
libraries' own."""

SAFE_METADATA = frozenset(
    {
        "ls_provider",
        "ls_model_name",
        "ls_model_type",
        "ls_temperature",
        "ls_max_tokens",
        "ls_tracing_sample_rate",
        "langgraph_node",
        "langgraph_step",
        "langgraph_triggers",
        "langgraph_path",
        "revision_id",
    }
)
"""The libraries' metadata keys that are sent: which model and provider
answered (LangSmith prices a call by them), and where in a graph a step ran.
Any other key is dropped, so a key a library adds later is not sent unread."""

USAGE_KEYS = frozenset(
    {
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "input_token_details",
        "output_token_details",
    }
)
"""What of a step's `usage_metadata` is sent: counts only."""

_MAX_TEXT = 128
"""The longest text value sent: an id or a name, never a sentence."""

_MAX_LIST = 16

_ERROR_TYPE = re.compile(r"[A-Za-z_][\w.]*")


def error_type(error: object) -> str:
    """An error as its type alone. Errors arrive as `repr(exc)` followed by a
    traceback, so the type is what stands before the first bracket."""
    first = str(error).lstrip().split("(", 1)[0].split("\n", 1)[0].strip()
    return first if _ERROR_TYPE.fullmatch(first) else "Error"


def safe_only(data: dict[str, Any]) -> dict[str, Any]:
    """The client's anonymizer, run on every step's metadata and error before
    it is sent (inputs and outputs are dropped before it is reached)."""
    if set(data) == {"error"}:
        return {"error": error_type(data["error"])}
    kept: dict[str, Any] = {}
    for key, value in data.items():
        if key == "usage_metadata":
            usage = _token_counts(value)
            if usage:
                kept[key] = usage
        elif key in SAFE_METADATA or key.startswith(OUR_KEYS):
            safe = _short(value)
            if safe is not None:
                kept[key] = safe
    return kept


def _short(value: object) -> object | None:
    if isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return value[:_MAX_TEXT]
    if isinstance(value, list | tuple):
        items = [v[:_MAX_TEXT] for v in value[:_MAX_LIST] if isinstance(v, str)]
        return items or None
    return None


def _is_count(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _token_counts(value: object) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    kept: dict[str, Any] = {}
    for key, count in value.items():
        if key not in USAGE_KEYS:
            continue
        if _is_count(count):
            kept[key] = count
        elif isinstance(count, Mapping):
            details = {str(k): v for k, v in count.items() if _is_count(v)}
            if details:
                kept[key] = details
    return kept or None


SAFE_EXTRA = frozenset({"metadata", "invocation_params", "batch_size"})
"""What of a run's `extra` is sent. `metadata` has passed `safe_only` by the
time it is sent; `invocation_params` is cut to `SAFE_SETTINGS`."""

SAFE_SETTINGS = frozenset(
    {
        "_type",
        "model",
        "model_name",
        "temperature",
        "reasoning_effort",
        "max_tokens",
        "max_output_tokens",
        "parallel_tool_calls",
        "use_responses_api",
    }
)
"""A model call's settings that are sent. The tools offered are not: their
descriptions are the agents' instructions."""


def _scrubbed_extra(extra: object) -> dict[str, Any] | None:
    if not isinstance(extra, Mapping):
        return None
    kept = {k: v for k, v in extra.items() if k in SAFE_EXTRA}
    settings = kept.get("invocation_params")
    if settings is not None:
        kept["invocation_params"] = (
            {
                k: v
                for k, v in settings.items()
                if k in SAFE_SETTINGS and isinstance(v, str | int | float | bool)
            }
            if isinstance(settings, Mapping)
            else {}
        )
    return kept


def _scrubbed_events(events: object) -> list[dict[str, Any]] | None:
    if not isinstance(events, list | tuple):
        return None
    return [
        {k: v for k, v in event.items() if k in ("name", "time")}
        for event in events
        if isinstance(event, Mapping)
    ]


class HidingClient(Client):
    """LangSmith's client, with the parts of a run its own hiding misses taken
    out as well, on every way a run is sent: created (`_run_transform`, which
    every create and batch goes through) or updated (`update_run`)."""

    def _run_transform(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        run = super()._run_transform(*args, **kwargs)
        # For a model LangChain cannot serialize this is its repr - whatever
        # it holds, a conversation included.
        run.pop("serialized", None)
        if "extra" in run:
            run["extra"] = _scrubbed_extra(run["extra"])
        if "events" in run:
            run["events"] = _scrubbed_events(run["events"])
        return run

    def update_run(self, *args: Any, **kwargs: Any) -> None:
        if "extra" in kwargs:
            kwargs["extra"] = _scrubbed_extra(kwargs["extra"])
        if "events" in kwargs:
            kwargs["events"] = _scrubbed_events(kwargs["events"])
        super().update_run(*args, **kwargs)


def client_options(settings: LangSmithSettings) -> dict[str, Any]:
    """What every LangSmith client here is built with: no input or output is
    sent, and metadata and errors pass `safe_only`."""
    return {
        "hide_inputs": True,
        "hide_outputs": True,
        "anonymizer": safe_only,
        # Python, platform and library versions are not needed to read a turn.
        "omit_traced_runtime_info": True,
        "tracing_sampling_rate": settings.sampling_rate,
    }


def build_client(settings: LangSmithSettings) -> HidingClient:
    """LangSmith's client, hiding every input and output in code."""
    assert settings.api_key is not None, "built only when a key is given"
    return HidingClient(
        api_url=settings.endpoint,
        api_key=settings.api_key.get_secret_value(),
        **client_options(settings),
    )


@dataclass(frozen=True, slots=True)
class Tracing:
    """Whether turns are traced, and where to. One per process (lifespan)."""

    client: Client | None
    project: str
    environment: str
    flush_timeout_s: float = 5.0

    @classmethod
    def off(cls) -> Tracing:
        return cls(client=None, project="", environment="")

    @classmethod
    def start(cls, settings: Settings) -> Tracing:
        """Switch tracing on or off for the whole process. Off is said
        explicitly too, so no environment variable can turn it on."""
        config = settings.langsmith
        environment = str(settings.environment)
        project = config.project or f"zory-agent-{environment}"
        if not config.active:
            configure_langsmith(enabled=False)
            return cls(client=None, project=project, environment=environment)
        client = build_client(config)
        configure_langsmith(client=client, enabled=True, project_name=project)
        logger.info("langsmith_tracing_on", project=project, sampling_rate=config.sampling_rate)
        return cls(
            client=client,
            project=project,
            environment=environment,
            flush_timeout_s=config.flush_timeout_s,
        )

    @property
    def on(self) -> bool:
        return self.client is not None

    @contextmanager
    def turn(self, *, store_id: int, session_id: str) -> Iterator[None]:
        """One chat turn: every step inside it is traced to this project,
        tagged with what finds the turn again - never what was said."""
        if self.client is None:
            with tracing_context(enabled=False):
                yield
            return
        metadata: dict[str, Any] = {
            "zory_store_id": store_id,
            "zory_session_id": session_id,
            "zory_environment": self.environment,
            "zory_prompt_version": luna_layer.version_of(PROMPT_VERSION),
        }
        trace_id = current_trace_id()
        if trace_id is not None:
            metadata["zory_trace_id"] = trace_id
        with tracing_context(
            enabled=True,
            client=self.client,
            project_name=self.project,
            metadata=metadata,
            tags=[self.environment],
        ):
            yield

    async def close(self) -> None:
        """Send what is still waiting, then leave LangSmith as it was found."""
        if self.client is not None:
            try:
                await asyncio.wait_for(
                    asyncio.to_thread(self.client.flush, self.flush_timeout_s),
                    timeout=self.flush_timeout_s + 1,
                )
            except TimeoutError:
                logger.warning("langsmith_flush_timed_out")
        configure_langsmith(client=None, enabled=None, project_name=None)


StepKind = Literal["tool", "llm", "embedding"]


class Step:
    """A step this service traces itself - a tool, or a model call made
    without LangChain - so it shows in its place in the turn's tree."""

    def __init__(self, run: RunTree | None) -> None:
        self._run = run

    def note(self, **values: str | int | None) -> None:
        """Metadata for the step; keys are prefixed `zory_` and pass
        `safe_only` like every other."""
        if self._run is None:
            return
        self._run.metadata.update({f"{OUR_KEYS}{k}": v for k, v in values.items() if v is not None})

    def tokens(self, usage: Mapping[str, Any] | None) -> None:
        """The step's token counts, kept as metadata: its outputs are never
        sent, and LangSmith reads a model call's tokens from either."""
        if self._run is None or not usage:
            return
        counts = _token_counts(usage)
        if counts:
            self._run.metadata["usage_metadata"] = counts


@asynccontextmanager
async def step(
    name: str, kind: StepKind, metadata: Mapping[str, str | int] | None = None
) -> AsyncIterator[Step]:
    """Trace a step under whatever step is running - a LangGraph node, a
    model call or another of ours. Nothing at all happens with tracing off."""
    if not tracing_is_enabled():
        yield Step(None)
        return
    async with langsmith_step(name, run_type=kind, metadata=dict(metadata or {})) as run:
        yield Step(run)


def model_metadata(model: str) -> dict[str, str]:
    """What LangSmith reads to name and price a model call."""
    return {"ls_provider": "openai", "ls_model_name": model}
