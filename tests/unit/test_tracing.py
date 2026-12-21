"""LangSmith tracing: each turn's steps are sent, never its words (CLAUDE.md 22).

The privacy tests run a real turn - the chat graph, the agents' graph, the
supervisor, Sara, a tool and her reply - through LangSmith's real client, with
only its HTTP session swapped for one that records what would have been sent.
What the customer said, what the agents were told and what they answered must
appear in none of it; the turn's shape, its tokens and its ids must.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
import requests
from app.core.config import LangSmithSettings
from app.integrations.llm import _usage
from app.observability.tracing import (
    TEAM_STEP,
    TURN_STEP,
    HidingClient,
    Tracing,
    client_options,
    error_type,
    safe_only,
    step,
)
from app.orchestration.graph import ChatGraphRunner
from app.prompts.agents.v2 import SUPERVISOR
from app.schemas.chat import ChatRequest
from app.schemas.retailer import RetailerContext
from langchain_core.tracers.langchain import wait_for_all_tracers
from langsmith import Client, tracing_context
from langsmith.utils import get_env_var, tracing_is_enabled
from pydantic import ValidationError

from tests.conftest import build_settings
from tests.unit.agents.fake_chat_model import call
from tests.unit.agents.fake_chat_model import step as model_step
from tests.unit.test_chat_api import Harness

SAID = "my number is 0555 123 4567, I live on Olaya street"
"""What the customer typed: none of it may leave."""

ANSWERED = "Here are three sofas for the flat on Olaya street"
"""What Sara answered: none of it may leave either."""

STORE = 50
SESSION = "s-trace-1"


class RecordingSession(requests.Session):
    """LangSmith's HTTP session, answering every call and keeping its body."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[tuple[str, str, str]] = []

    def request(  # type: ignore[override]
        self, method: str, url: str, *args: Any, **kwargs: Any
    ) -> requests.Response:
        body = kwargs.get("data")
        if body is None and kwargs.get("json") is not None:
            body = json.dumps(kwargs["json"])
        if isinstance(body, bytes):
            body = body.decode("utf-8", errors="replace")
        self.sent.append((method, url, "" if body is None else str(body)))
        response = requests.Response()
        response.status_code = 200
        response._content = b"{}"
        response.headers["Content-Type"] = "application/json"
        response.url = url
        return response

    def runs(self) -> list[dict[str, Any]]:
        """Every run created or updated, as LangSmith would receive it."""
        found: list[dict[str, Any]] = []
        for _, url, body in self.sent:
            if "/runs" in url and body:
                found.append(json.loads(body))
        return found

    def everything(self) -> str:
        return "\n".join(body for _, _, body in self.sent)


@pytest.fixture
def recording() -> Iterator[tuple[Client, RecordingSession]]:
    session = RecordingSession()
    client = HidingClient(
        api_url="https://langsmith.test",
        api_key="langsmith-test-key",
        session=session,
        auto_batch_tracing=False,
        **client_options(LangSmithSettings(api_key="langsmith-test-key")),
    )
    yield client, session
    wait_for_all_tracers()


def a_tracing(client: Client) -> Tracing:
    return Tracing(client=client, project="zory-agent-test", environment="test")


async def a_traced_turn(tracing: Tracing) -> Harness:
    search = {"commerce_category": "seating", "commerce_subcategory": "sofa"}
    harness = Harness(
        [
            model_step(call("search_products", "s", search=search)),
            model_step(call("respond", "r", message=ANSWERED)),
        ]
    )
    request = ChatRequest(session_id=SESSION, store_id=STORE, message=f"show me sofas, {SAID}")
    await ChatGraphRunner(tracing).run(harness._runtime(), request, RetailerContext(store_id=STORE))
    wait_for_all_tracers()
    return harness


# ── nothing said leaves ═════════════════════════════════════════════════════


async def test_a_traced_turn_sends_none_of_the_conversation(
    recording: tuple[Client, RecordingSession],
) -> None:
    client, session = recording

    harness = await a_traced_turn(a_tracing(client))

    sent = session.everything()
    assert session.runs(), "the turn was traced"
    assert "show me sofas" not in sent
    for words in (SAID, ANSWERED, *SAID.split(", ")):
        assert words not in sent
    # Nor what the agents were told: their instructions and the brief.
    assert SUPERVISOR[:60] not in sent
    told_sara = "\n".join(harness.told(0))
    assert told_sara[:60] not in sent
    assert "langsmith-test-key" not in sent


async def test_every_run_is_sent_without_inputs_or_outputs(
    recording: tuple[Client, RecordingSession],
) -> None:
    client, session = recording

    await a_traced_turn(a_tracing(client))

    for run in session.runs():
        assert run.get("inputs") in (None, {}), run.get("name")
        assert run.get("outputs") in (None, {}), run.get("name")


async def test_the_turn_is_sent_as_its_steps(
    recording: tuple[Client, RecordingSession],
) -> None:
    client, session = recording

    await a_traced_turn(a_tracing(client))

    names = {run.get("name") for run in session.runs()}
    assert {TURN_STEP, TEAM_STEP, "load_session", "run_agents", "persist_session"} <= names
    assert {"supervisor", "sara", "search_products"} <= names


async def test_each_step_carries_the_turns_ids(
    recording: tuple[Client, RecordingSession],
) -> None:
    client, session = recording

    await a_traced_turn(a_tracing(client))

    root = next(r for r in session.runs() if r.get("name") == TURN_STEP)
    metadata = root["extra"]["metadata"]
    assert metadata["zory_store_id"] == STORE
    assert metadata["zory_session_id"] == SESSION
    assert metadata["zory_environment"] == "test"
    assert metadata["zory_prompt_version"]
    tool = next(r for r in session.runs() if r.get("name") == "search_products")
    assert tool["extra"]["metadata"]["zory_agent"] == "sara"


async def test_a_tools_outcome_is_noted(
    recording: tuple[Client, RecordingSession],
) -> None:
    client, session = recording

    await a_traced_turn(a_tracing(client))

    noted = [
        run["extra"]["metadata"]
        for run in session.runs()
        if run.get("name") == "search_products" and run.get("extra", {}).get("metadata")
    ]
    assert any(m.get("zory_status") == "ok" for m in noted)


async def test_an_error_is_sent_as_its_type_alone(
    recording: tuple[Client, RecordingSession],
) -> None:
    client, session = recording

    with (
        pytest.raises(ValueError, match="Olaya"),
        a_tracing(client).turn(store_id=STORE, session_id=SESSION),
    ):
        async with step("search_products", "tool", {"zory_agent": "sara"}):
            raise ValueError(SAID)
    wait_for_all_tracers()
    client.flush()

    errors = [run["error"] for run in session.runs() if run.get("error")]
    assert errors == ["ValueError"]
    assert "Olaya" not in session.everything()


async def test_a_steps_tokens_are_sent_without_its_text(
    recording: tuple[Client, RecordingSession],
) -> None:
    client, session = recording

    with a_tracing(client).turn(store_id=STORE, session_id=SESSION):
        async with step("parse:Interpretation", "llm", {"ls_model_name": "a-model"}) as traced:
            traced.tokens({"input_tokens": 120, "output_tokens": 30, "total_tokens": 150})
    client.flush()

    usage = [
        run["extra"]["metadata"]["usage_metadata"]
        for run in session.runs()
        if "usage_metadata" in run.get("extra", {}).get("metadata", {})
    ]
    assert usage == [{"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}]


# ── off means off ═══════════════════════════════════════════════════════════


@pytest.fixture
def environment_asks_for_tracing(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """`LANGSMITH_TRACING=true` in the process environment. LangSmith caches
    what it read of the environment, so the cache is emptied around it."""
    forget = get_env_var.cache_clear  # type: ignore[attr-defined]
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    forget()
    yield
    monkeypatch.delenv("LANGSMITH_TRACING")
    forget()


@pytest.mark.usefixtures("environment_asks_for_tracing")
async def test_tracing_off_sends_nothing_even_when_the_environment_asks(
    recording: tuple[Client, RecordingSession],
) -> None:
    """LangSmith's own default client hides nothing, so a stray
    `LANGSMITH_TRACING=true` must not turn it on."""
    client, session = recording

    with (
        tracing_context(client=client),
        Tracing.off().turn(store_id=STORE, session_id=SESSION),
    ):
        assert not tracing_is_enabled()
        async with step("search_products", "tool") as traced:
            traced.note(status="ok")

    assert session.sent == []


@pytest.mark.usefixtures("environment_asks_for_tracing")
async def test_starting_with_tracing_off_overrides_the_environment() -> None:
    tracing = Tracing.start(build_settings())
    try:
        assert not tracing.on
        assert not tracing_is_enabled()
    finally:
        await tracing.close()


# ── what may leave ══════════════════════════════════════════════════════════


def test_an_error_is_reduced_to_its_type() -> None:
    raised = f"ValueError('{SAID}')\n\nTraceback (most recent call last):\n  ..."

    assert safe_only({"error": raised}) == {"error": "ValueError"}
    assert error_type("LLMResponseInvalidError(reason='x')") == "LLMResponseInvalidError"
    assert error_type("openai.BadRequestError('quoted words')") == "openai.BadRequestError"
    assert error_type(SAID) == "Error"


def test_only_named_and_our_own_metadata_is_kept() -> None:
    kept = safe_only(
        {
            "ls_model_name": "gpt-x",
            "langgraph_node": "sara",
            "langgraph_path": ["__pregel_pull", "sara"],
            "zory_store_id": 50,
            "a_new_library_key": SAID,
            "zory_note": {"nested": SAID},
        }
    )

    assert kept == {
        "ls_model_name": "gpt-x",
        "langgraph_node": "sara",
        "langgraph_path": ["__pregel_pull", "sara"],
        "zory_store_id": 50,
    }


def test_a_long_text_value_is_cut_to_an_ids_length() -> None:
    kept = safe_only({"zory_session_id": "x" * 500})

    assert kept == {"zory_session_id": "x" * 128}


def test_token_counts_keep_only_numbers() -> None:
    kept = safe_only(
        {
            "usage_metadata": {
                "input_tokens": 10,
                "output_tokens": 5,
                "total_tokens": 15,
                "input_token_details": {"cache_read": 4, "note": SAID},
                "said": SAID,
            }
        }
    )

    assert kept == {
        "usage_metadata": {
            "input_tokens": 10,
            "output_tokens": 5,
            "total_tokens": 15,
            "input_token_details": {"cache_read": 4},
        }
    }


def test_a_responses_api_usage_reads_as_token_counts() -> None:
    class Details:
        cached_tokens = 64
        reasoning_tokens = 12

    class Usage:
        input_tokens = 300
        output_tokens = 40
        total_tokens = 340
        input_tokens_details = Details()
        output_tokens_details = Details()

    assert _usage(Usage()) == {
        "input_tokens": 300,
        "output_tokens": 40,
        "total_tokens": 340,
        "input_token_details": {"cache_read": 64},
        "output_token_details": {"reasoning": 12},
    }
    assert _usage(None) is None


# ── settings ════════════════════════════════════════════════════════════════


def test_tracing_is_on_only_with_a_key() -> None:
    assert not LangSmithSettings().active
    assert LangSmithSettings(api_key="k").active
    assert not LangSmithSettings(api_key="k", enabled=False).active


def test_the_endpoint_must_be_https() -> None:
    with pytest.raises(ValidationError):
        LangSmithSettings(endpoint="http://api.smith.langchain.com")


def test_the_key_comes_from_the_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZORY_LANGSMITH__API_KEY", "lsv2-not-real")
    monkeypatch.setenv("ZORY_LANGSMITH__ENDPOINT", "https://eu.api.smith.langchain.com")

    settings = build_settings()

    assert settings.langsmith.active
    assert settings.langsmith.endpoint == "https://eu.api.smith.langchain.com"
    assert "lsv2-not-real" not in json.dumps(settings.redacted())
    assert settings.redacted()["langsmith_tracing"] is True


async def test_starting_with_a_key_turns_tracing_on_with_hiding_until_closed() -> None:
    settings = build_settings(langsmith={"api_key": "lsv2-not-real"})

    tracing = Tracing.start(settings)
    try:
        assert tracing.on
        assert isinstance(tracing.client, HidingClient)
        assert tracing.project == f"zory-agent-{settings.environment}"
        assert tracing_is_enabled()
    finally:
        await tracing.close()

    assert not tracing_is_enabled()
