"""First-run polish: the minutes flags, readable search, and help that names what is required."""

from __future__ import annotations

import argparse

import pytest

from agentplane.cli.verbs import minutes_value


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("5", 5.0), ("5m", 5.0), ("5min", 5.0), ("5 mins", 5.0), ("2.5m", 2.5)],
)
def test_minutes_accepts_a_number_with_an_optional_unit(raw: str, expected: float) -> None:
    assert minutes_value(raw) == expected


@pytest.mark.parametrize("raw", ["soon", "m", "0", "-3m"])
def test_minutes_refuses_what_is_not_a_positive_number(raw: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="minutes"):
        minutes_value(raw)
