"""When approved work counts as being in the main branch."""

from __future__ import annotations

from typing import Any

import pytest

from agentplane.domain.pulls import IN_MAIN, NOT_IN_MAIN, UNKNOWN, approved_head, landing


@pytest.mark.parametrize(
    ("seen", "recorded", "other_head", "state"),
    [
        (True, False, False, IN_MAIN),
        (True, True, False, IN_MAIN),
        (False, False, False, NOT_IN_MAIN),
        # A reported merge is not proof, and neither is its absence here.
        (False, True, False, UNKNOWN),
        (False, False, True, UNKNOWN),
        (None, False, False, UNKNOWN),
        (None, True, False, UNKNOWN),
    ],
)
def test_the_state_follows_what_git_shows(
    seen: bool | None, recorded: bool, other_head: bool, state: str
) -> None:
    assert landing(seen, recorded_merged=recorded, other_head=other_head) == state


@pytest.mark.parametrize(
    ("payload", "head"),
    [
        ({"heads": {"7": "aaa", "8": "bbb"}, "head_sha": "ccc"}, "aaa"),
        ({"heads": {"8": "bbb"}, "head_sha": "ccc"}, "ccc"),
        ({"head_sha": " ccc "}, "ccc"),
        ({"heads": "broken"}, ""),
        ({}, ""),
    ],
)
def test_the_head_a_gate_2_approval_kept(payload: dict[str, Any], head: str) -> None:
    assert approved_head(payload, 7) == head
