"""Turn rules for ask and order threads (domain/talk.py: turn_for)."""

from __future__ import annotations

from typing import Any

import pytest

from agentplane.domain.talk import turn_for


def _thread(status: str = "open") -> dict[str, Any]:
    return {"status": status, "from_agent": "ap-core", "to_agent": "dev-mcp-agent-1"}


@pytest.mark.parametrize(
    ("status", "agent", "last", "expected"),
    [
        ("closed", "ap-core", None, None),
        ("escalated", "ap-core", None, "moderate"),
        ("escalated", "stranger", None, "moderate"),
        ("answered", "ap-core", None, "close"),
        ("answered", "dev-mcp-agent-1", None, None),
    ],
)
def test_terminal_and_escalated_threads(
    status: str, agent: str, last: dict[str, Any] | None, expected: str | None
) -> None:
    assert turn_for(_thread(status), last, agent) == expected


def test_receiver_replies_when_asker_spoke_last() -> None:
    last = {"author": "ap-core", "status_line": "working"}
    assert turn_for(_thread(), last, "dev-mcp-agent-1") == "reply"


def test_receiver_waits_after_its_own_message() -> None:
    last = {"author": "dev-mcp-agent-1", "status_line": "working"}
    assert turn_for(_thread(), last, "dev-mcp-agent-1") is None


def test_receiver_with_no_messages_yet_replies() -> None:
    assert turn_for(_thread(), None, "dev-mcp-agent-1") == "reply"


def test_asker_waits_while_receiver_works() -> None:
    last = {"author": "dev-mcp-agent-1", "status_line": "working"}
    assert turn_for(_thread(), last, "ap-core") is None


def test_asker_replies_when_receiver_is_blocked() -> None:
    last = {"author": "dev-mcp-agent-1", "status_line": "blocked"}
    assert turn_for(_thread(), last, "ap-core") == "reply"


def test_unrelated_agent_has_no_turn() -> None:
    assert turn_for(_thread(), None, "ap-architect") is None
