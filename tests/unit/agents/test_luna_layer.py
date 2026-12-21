"""The Luna prompt layer: always on, every line lands on the instructions as written."""

from __future__ import annotations

import pytest
from app.agents.tools.catalog import build_registry
from app.agents.tools.schemas import ToolSchemas
from app.prompts.agents import luna_layer
from app.prompts.agents.v2 import (
    DESIGN_KNOWLEDGE,
    ROLES,
    SHARED,
    VERSION,
    agent_instructions,
)
from app.schemas.agent_persona import AgentPersona
from app.schemas.query import build_constrained_interpretation
from app.taxonomy.rooms import load_room_pieces
from app.taxonomy.seating import load_seating_semantics

from tests.unit.agents.fakes import ATTRIBUTES, TAXONOMY

REGISTRY = build_registry(
    ToolSchemas(
        interpretation=build_constrained_interpretation(TAXONOMY, ATTRIBUTES),
        attributes=ATTRIBUTES,
        room_pieces=load_room_pieces(
            taxonomy=TAXONOMY, seating=load_seating_semantics(taxonomy=TAXONOMY)
        ),
    )
)


def _description(name: str) -> str:
    tool = REGISTRY.get(name)
    assert tool is not None, name
    return tool.openai_schema()["function"]["description"]


def _as_written(agent: AgentPersona) -> str:
    """An agent's instructions as `v2.py` writes them, before Luna's lines."""
    knowledge = f"\n{DESIGN_KNOWLEDGE}" if agent is AgentPersona.NORA else ""
    return f"{SHARED}\n{ROLES[agent]}{knowledge}"


@pytest.mark.parametrize("agent", list(AgentPersona), ids=lambda a: a.value)
def test_every_agent_reads_its_first_and_last_lines(agent: AgentPersona) -> None:
    written = _as_written(agent)
    tuned = agent_instructions(agent)

    for key in ("shared", agent.value):
        if first := luna_layer.FIRST.get(key):
            assert first in tuned
        if last := luna_layer.LAST.get(key):
            assert last in tuned
        for old, new in luna_layer.REPLACE.get(key, []):
            assert written.count(old) == 1, old[:60]
            assert new in tuned
    assert len(tuned) > len(written)


def test_every_tool_note_names_a_real_tool_and_lands_on_it() -> None:
    for name, note in luna_layer.TOOL_NOTES.items():
        assert _description(name).endswith(note), name


def test_the_instructions_are_the_written_ones_with_the_layer_applied() -> None:
    for agent in AgentPersona:
        assert agent_instructions(agent) == luna_layer.apply(agent.value, _as_written(agent))


def test_traces_and_caches_name_the_layer() -> None:
    assert luna_layer.version_of(VERSION) == f"{VERSION}+{luna_layer.VERSION}"


def test_a_replacement_that_no_longer_matches_is_refused() -> None:
    with pytest.raises(ValueError, match="matches 0 times"):
        luna_layer.apply("sara", "a prompt with none of the replaced lines")


@pytest.mark.parametrize(
    "forbidden",
    ["gpt-", "claude-", "-index", "http://", "https://", "SAR ", "core_product", "step by step"],
)
def test_the_layer_says_nothing_a_prompt_may_not(forbidden: str) -> None:
    """The same boundary as `test_prompt_boundary`, for the words kept in JSON."""
    words = [
        *luna_layer.FIRST.values(),
        *luna_layer.LAST.values(),
        *luna_layer.TOOL_NOTES.values(),
        *(new for pairs in luna_layer.REPLACE.values() for _, new in pairs),
    ]
    assert all(forbidden.lower() not in text.lower() for text in words)
