"""The limits on finishing an agent."""

from __future__ import annotations

from typing import Any

import pytest

from agentplane.domain.agents import FinishFacts, finish_refusal


def _facts(**changes: Any) -> FinishFacts:
    return FinishFacts(**{"agent_id": "dev-1", "actor": "boss", "by_human": False, **changes})


def test_an_agent_with_nothing_wrong_passes() -> None:
    assert finish_refusal(_facts()) is None


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"actor": "dev-1"}, "you cannot finish yourself"),
        ({"is_master": True}, "only the human can finish a master"),
        ({"quarantined": True}, "it is quarantined; release it first"),
        (
            {"named_in": "qa_agent"},
            "it is named in the setting qa_agent; the human names another first",
        ),
        ({"waits_for_human": ("ask_1", "ask_2")}, "it waits for the human: ask_1, ask_2"),
        ({"from_a_master": False}, "no master gave it work; only the human can finish it"),
        (
            {"unsaved": "/work/dev-1: 2 changed, 1 new"},
            "unsaved work in /work/dev-1: 2 changed, 1 new. "
            "It commits and pushes, or you name who saves it",
        ),
        (
            {"open_work": ("task_1", "tkt_2")},
            "it has open work: task_1, tkt_2; reassign it first",
        ),
        ({"busy": True}, "it is busy; try again when it stops"),
        ({"owes_handover": True}, "ask it to run agentplane checkpoint first"),
    ],
)
def test_each_limit_refuses_the_master(changes: dict[str, Any], reason: str) -> None:
    assert finish_refusal(_facts(**changes)) == reason


@pytest.mark.parametrize(
    "changes",
    [{"is_master": True}, {"from_a_master": False}, {"owes_handover": True}],
)
def test_the_human_may_pass(changes: dict[str, Any]) -> None:
    assert finish_refusal(_facts(actor="human", by_human=True, **changes)) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"quarantined": True},
        {"named_in": "master_address"},
        {"waits_for_human": ("ask_1",)},
        {"unsaved": "/work/dev-1: 1 new"},
        {"open_work": ("task_1",)},
        {"busy": True},
    ],
)
def test_the_other_limits_hold_for_the_human_too(changes: dict[str, Any]) -> None:
    assert finish_refusal(_facts(actor="human", by_human=True, **changes)) is not None
