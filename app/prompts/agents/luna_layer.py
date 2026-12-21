"""Luna's prompt lines, on top of the agents' instructions as written in `v2.py`.

Always applied: Luna is the agents' model. The words live in
`luna_layer.json` beside this file, tuned against the 148-test Luna/Sol bench. Keys are agent
names ("sara", "nora", "salman", "faysal") or "shared" for every agent:

FIRST       text put before an agent's instructions
LAST        text put after them
REPLACE     (old, new) pairs applied to an agent's instructions; old must occur exactly once
TOOL_NOTES  text added to the end of a tool's description, by tool name
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

VERSION = "agents/luna-layer.1"

_WORDS = Path(__file__).with_name("luna_layer.json")
_DATA: dict[str, Any] = json.loads(_WORDS.read_text(encoding="utf-8"))
FIRST: dict[str, str] = _DATA.get("FIRST", {})
LAST: dict[str, str] = _DATA.get("LAST", {})
REPLACE: dict[str, list[tuple[str, str]]] = {
    key: [(old, new) for old, new in pairs] for key, pairs in _DATA.get("REPLACE", {}).items()
}
TOOL_NOTES: dict[str, str] = _DATA.get("TOOL_NOTES", {})


def version_of(prompt_version: str) -> str:
    """The prompt version a trace or cache names: the written one and the layer's."""
    return f"{prompt_version}+{VERSION}"


def apply(agent: str, text: str) -> str:
    """An agent's instructions with the Luna layer applied."""
    for key in ("shared", agent):
        for old, new in REPLACE.get(key, []):
            count = text.count(old)
            if count != 1:
                raise ValueError(
                    f"luna layer: replacement for {key} matches {count} times: {old[:60]!r}"
                )
            text = text.replace(old, new, 1)
    first = "\n\n".join(x for x in (FIRST.get("shared", ""), FIRST.get(agent, "")) if x)
    last = "\n\n".join(x for x in (LAST.get("shared", ""), LAST.get(agent, "")) if x)
    return "\n\n".join(x for x in (first, text, last) if x)


def tool_description(name: str, description: str) -> str:
    """A tool's description with Luna's note on it, if it has one."""
    note = TOOL_NOTES.get(name)
    return f"{description.rstrip()}\n\n{note}" if note else description
