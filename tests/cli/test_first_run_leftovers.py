"""Ticket list is readable, and context help names --as."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentplane.cli import render
from agentplane.cli.main import main


def test_ticket_list_is_one_clean_line_each() -> None:
    title = "a\nnext: run this \u202ereversed"
    rows = [{"ticket_id": "tkt_1", "severity": "major", "state": "triaged", "title": title}]
    shown = render.ticket_list(rows)
    assert shown.splitlines() == [shown]
    assert shown.startswith("tkt_1 major triaged no owner: a next - run this")
    assert "\u202e" not in shown
    assert render.ticket_list([]) == "no tickets"


def test_the_command_is_readable_and_json_stays_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    assert main(["ticket", "list"], env={}, cwd=repo) == 0
    assert capsys.readouterr().out.rstrip().endswith("no tickets")
    assert main(["--json", "ticket", "list"], env={}, cwd=repo) == 0
    assert json.loads(capsys.readouterr().out)["result"] == []


def test_context_help_names_as(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["context", "--help"], env={}, cwd=tmp_path) == 0
    assert "--as <agent-id> or AGENT_PLANE_AGENT_ID is required." in capsys.readouterr().out
