"""Monitor vocabulary and the inbox filter (domain/monitor.py)."""

from __future__ import annotations

from typing import Any

import pytest

from agentplane.domain.monitor import (
    FIELDS,
    FYI_RETENTION_DAYS,
    INBOX_RULES,
    RAW_RETENTION_DAYS,
    ROLLUP_RETENTION_DAYS,
    RULES,
    STATE_FOR,
    agent_status,
    listening,
    personal_items,
    recently_active,
)


def test_monitor_vocabulary_and_retention() -> None:
    assert FIELDS == ("ts", "sid", "ag", "ev", "tool", "tuid", "ms", "nt", "rt")
    assert RULES == ("silent", "long_tool", "waiting", "deaf", "bg_crashed", "stale", "host")
    assert INBOX_RULES == ("silent", "long_tool", "waiting", "deaf", "bg_crashed")
    assert set(INBOX_RULES) <= set(RULES)
    assert (RAW_RETENTION_DAYS, ROLLUP_RETENTION_DAYS, FYI_RETENTION_DAYS) == (7, 30, 90)


def test_state_for_maps_events_to_states() -> None:
    assert STATE_FOR["session_end"] == "offline"
    assert STATE_FOR["pre_tool"] == "in_tool"
    assert set(STATE_FOR.values()) <= {"idle", "busy", "in_tool", "offline"}


def test_personal_items_drops_shared_master_work() -> None:
    items: list[dict[str, Any]] = [
        {"kind": "ask", "action": "reply"},
        {"kind": "ask", "action": "moderate"},
        {"kind": "ticket", "action": "triage"},
        {"kind": "ticket", "action": "close"},
        {"kind": "ticket", "action": "start"},
    ]
    assert personal_items(items) == [
        {"kind": "ask", "action": "reply"},
        {"kind": "ticket", "action": "start"},
    ]


def test_a_listener_counts_while_up_or_just_ended() -> None:
    assert listening("up", ended_min_ago=float("inf"))
    assert listening("down", ended_min_ago=3)
    assert not listening("down", ended_min_ago=15)


def test_recently_active_takes_the_newest_sign_of_life() -> None:
    assert recently_active(float("inf"), 1)
    assert not recently_active(float("inf"), 15)


@pytest.mark.parametrize(
    ("state", "up", "now", "age", "ended", "expected"),
    [
        ("in_tool", True, True, 1, False, "working"),
        ("unknown", False, False, 3, False, "working"),
        ("idle", True, True, 1, False, "waiting"),
        ("waiting_human", False, False, 90, False, "waiting"),
        ("waiting_human", True, False, 3 * 24 * 60, False, "waiting"),
        ("waiting_human", False, False, 3 * 24 * 60, False, "gone"),
        ("unknown", True, False, 90, False, "waiting"),
        ("stale", False, False, 90, False, "not reachable"),
        ("offline", False, False, 3, True, "gone"),
        ("offline", True, True, 3, True, "gone"),
        ("unknown", False, False, 24 * 60, False, "gone"),
        ("unknown", False, False, float("inf"), False, "gone"),
    ],
)
def test_an_agent_has_one_of_four_statuses(
    state: str, up: bool, now: bool, age: float, ended: bool, expected: str
) -> None:
    found = agent_status(
        state=state, listener_up=up, listening_now=now, active_age_min=age, ended=ended
    )

    assert found == expected
