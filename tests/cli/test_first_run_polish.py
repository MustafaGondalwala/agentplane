"""First-run polish: the minutes flags, readable search, and help that names what is required."""

from __future__ import annotations

import argparse
from pathlib import Path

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


def test_search_before_index_says_so_and_creates_no_index(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from agentplane.cli.main import main

    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "tax.py").write_text("def tax(x):\n    return x\n", encoding="utf-8")
    cfg = str(tmp_path / "config.toml")

    rc = main(["--config", cfg, "search", "tax", str(repo)], env={}, cwd=repo)

    out = capsys.readouterr().out
    assert rc == 0
    assert "Nothing is indexed yet: run agentplane index." in out
    assert not (repo / ".agentplane" / "index.db").exists()
