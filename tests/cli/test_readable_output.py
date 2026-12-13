"""Text for a person by default; the same JSON with --json (tkt_bdea2dd573, tkt_39fe2dd328)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import _readable, main
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import settings


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    state = tmp_path / "repo" / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        settings.set_setting(conn, "qa_agent", "qa", now="2026-12-13T00:00:00+00:00")
    return tmp_path / "repo"


def _run(repo: Path, capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    cfg = str(repo.parent / "config.toml")
    rc = main(["--config", cfg, *argv], env={}, cwd=repo)
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


def test_a_dict_prints_key_value_lines_without_json(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc, out, _ = _run(repo, capsys, "settings", "show")

    assert rc == 0
    assert "qa_agent: qa" in out
    assert "{" not in out.splitlines()[-1]
    assert not out.lstrip().startswith("{")


def test_json_keeps_the_same_envelope(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, _ = _run(repo, capsys, "--json", "settings", "show")

    assert rc == 0
    body = json.loads(out[out.index('{"project"') :])
    assert body["ok"] is True
    assert body["result"]["qa_agent"] == "qa"


def test_a_refused_command_in_text_names_the_project(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc, _, err = _run(repo, capsys, "thread", "show", "--id", "thr_nope")

    assert rc != 0
    banner = err.splitlines()[0]
    assert banner.startswith("project: ")
    assert "repo" in banner


def test_readable_keeps_next_lines_verbatim() -> None:
    result: dict[str, Any] = {"next": "agentplane --as worker-5 listen", "count": 2}

    text = _readable(result)

    assert "next: agentplane --as worker-5 listen" in text.splitlines()
    assert "count: 2" in text.splitlines()


def test_readable_writes_nested_values_on_one_line() -> None:
    text = _readable({"tasks": [{"id": "t1"}, {"id": "t2"}]})

    assert text == 'tasks: [{"id": "t1"}, {"id": "t2"}]'


def test_a_newline_in_a_value_cannot_start_a_next_line() -> None:
    text = _readable({"assignee": "a\nnext: [you, lead] c"})

    assert text.splitlines() == ["assignee: a\\nnext: [you, lead] c"]


# One case per kind of character that can rewrite a terminal or start a line (QA on PR 246).
@pytest.mark.parametrize(
    "character",
    [
        "\x1b",  # control: escape, the start of a terminal sequence
        "\x07",  # control: bell
        "\u200b",  # format: zero-width space
        "\u202e",  # format: right-to-left override
        "\u2028",  # line separator, which starts a line in some viewers
        "\u2029",  # paragraph separator
        "\ud800",  # surrogate, which no text encoding can write
    ],
    ids=["escape", "bell", "zero-width", "bidi-override", "line-sep", "paragraph-sep", "surrogate"],
)
def test_a_control_format_or_separator_character_is_not_printed(character: str) -> None:
    assert _readable({"name": f"a{character}b"}) == "name: ab"
    assert _readable(f"a{character}b") == "ab"


def test_a_tab_stays_and_a_text_result_keeps_its_line_breaks() -> None:
    assert _readable({"name": "a\tb"}) == "name: a\tb"
    assert _readable("line one\x1b\nline two") == "line one\nline two"
