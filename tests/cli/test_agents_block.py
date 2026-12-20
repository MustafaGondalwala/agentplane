"""``init`` and ``uninstall`` change only a block in ``AGENTS.md`` that ``init`` wrote."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from agentplane.cli.main import _doctor_client
from agentplane.cli.project import ResolvedProject
from agentplane.runtimes.client_config import (
    AGENTS_BLOCK,
    MARKER_END,
    MARKER_START,
    ClaudeCodeWriter,
    ClientConfigError,
    apply_planned,
    uninstall_client,
)
from agentplane.services.clock import utc_now

_EARLIER = (
    f"{MARKER_START}\n## agentplane\n\nRegister with `agentplane agent register`, then keep "
    "`agentplane listen` running. Acknowledge every ask first with a status and an ETA. "
    "Context for this checkout comes from the session-start hook and from `agentplane sync`."
    f"\n{MARKER_END}\n"
)


def _init(repo: Path) -> None:
    planned = ClaudeCodeWriter().plan(repo, project_id="p", port=1234)
    apply_planned(repo, planned, state_dir=repo / ".agentplane", project_id="p", clock=utc_now)


def _agents(repo: Path) -> str:
    return (repo / "AGENTS.md").read_bytes().decode("utf-8")


@pytest.mark.parametrize(
    "notes",
    [
        f"{MARKER_START}\nmine\n",
        f"mine\n{MARKER_END}\nmore\n",
        f"{AGENTS_BLOCK.replace('running', 'going')}mine\n",
    ],
    ids=["lone start", "lone end", "edited block"],
)
def test_a_doubtful_marker_leaves_the_file_and_names_the_lines(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, notes: str
) -> None:
    (tmp_path / "AGENTS.md").write_text(notes, encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        _init(tmp_path)
        _init(tmp_path)
        result = uninstall_client(tmp_path, tmp_path / ".agentplane")
    assert _agents(tmp_path) == notes
    assert "AGENTS.md" in result["skipped"]
    assert "For the human" in caplog.text and "on line" in caplog.text


@pytest.mark.parametrize(
    "notes",
    [
        f"we use {MARKER_START} markers\nmine\n",
        "mine\r\nmore\r\n",
    ],
    ids=["marker in a sentence", "windows line ends"],
)
def test_user_text_survives_init_twice_and_uninstall(tmp_path: Path, notes: str) -> None:
    (tmp_path / "AGENTS.md").write_bytes(notes.encode())
    _init(tmp_path)
    _init(tmp_path)
    written = _agents(tmp_path)
    assert written.startswith(notes) and written.count("## agentplane") == 1
    if "\r\n" in notes:
        assert "\n" not in written.replace("\r\n", "")
    uninstall_client(tmp_path, tmp_path / ".agentplane")
    assert _agents(tmp_path) == notes


@pytest.mark.parametrize(
    "block", [AGENTS_BLOCK + AGENTS_BLOCK, _EARLIER], ids=["two blocks", "earlier release"]
)
def test_blocks_init_wrote_are_replaced_and_removed(tmp_path: Path, block: str) -> None:
    (tmp_path / "AGENTS.md").write_text("before\n" + block + "after\n", encoding="utf-8")
    _init(tmp_path)
    assert _agents(tmp_path) == "before\nafter\n" + AGENTS_BLOCK
    uninstall_client(tmp_path, tmp_path / ".agentplane")
    assert _agents(tmp_path) == "before\nafter\n"


def test_text_added_to_a_file_init_created_is_kept(tmp_path: Path) -> None:
    _init(tmp_path)
    (tmp_path / "AGENTS.md").write_text(AGENTS_BLOCK + "mine\n", encoding="utf-8")
    uninstall_client(tmp_path, tmp_path / ".agentplane")
    assert _agents(tmp_path) == "mine\n"


def test_a_file_that_is_not_utf8_is_left_alone_by_uninstall(tmp_path: Path) -> None:
    _init(tmp_path)
    data = AGENTS_BLOCK.encode() + b"caf\xe9\n"
    (tmp_path / "AGENTS.md").write_bytes(data)
    result = uninstall_client(tmp_path, tmp_path / ".agentplane")
    assert (tmp_path / "AGENTS.md").read_bytes() == data
    assert "AGENTS.md" in result["skipped"]


def test_a_lone_marker_is_reported_unchanged_and_doctor_names_a_human_edit(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(f"{MARKER_START}\nmine\n", encoding="utf-8")
    planned = ClaudeCodeWriter().plan(tmp_path, project_id="p", port=1234)
    applied = apply_planned(
        tmp_path, planned, state_dir=tmp_path / ".agentplane", project_id="p", clock=utc_now
    )
    assert "AGENTS.md" not in applied
    assert _agents(tmp_path) == f"{MARKER_START}\nmine\n"

    resolved = ResolvedProject(
        id="p",
        name="p",
        repo_path=tmp_path,
        state_dir=tmp_path / ".agentplane",
        db_path=tmp_path / ".agentplane" / "plane.db",
        source="test",
    )
    check = _doctor_client(resolved, tmp_path / "c.toml")
    assert check["ok"] is False
    assert "a person deletes that marker line by hand" in check["detail"]
    assert check["next"] is None


def test_a_file_that_is_not_utf8_is_named_by_init(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_bytes("caf\xe9 notes\n".encode("latin-1"))
    with pytest.raises(ClientConfigError, match=r"AGENTS\.md is not UTF-8"):
        ClaudeCodeWriter().plan(tmp_path, project_id="p", port=1234)


def test_a_block_inside_a_code_fence_is_the_users_text(tmp_path: Path) -> None:
    original = f"```\n{AGENTS_BLOCK}```\nmine\n"
    (tmp_path / "AGENTS.md").write_text(original, encoding="utf-8")
    _init(tmp_path)
    assert _agents(tmp_path).startswith(original)
    uninstall_client(tmp_path, tmp_path / ".agentplane")
    assert _agents(tmp_path) == original


def test_an_agents_file_empty_before_init_stays_empty_after_uninstall(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("", encoding="utf-8")
    _init(tmp_path)
    assert AGENTS_BLOCK in _agents(tmp_path)
    uninstall_client(tmp_path, tmp_path / ".agentplane")
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == ""


@pytest.mark.parametrize(
    "notes",
    [
        "```inline``` note\nmine\n",
        "```python\nmine\n",
    ],
    ids=["inline triple backticks", "unclosed fence"],
)
def test_an_inline_or_unclosed_fence_does_not_hide_our_block(tmp_path: Path, notes: str) -> None:
    (tmp_path / "AGENTS.md").write_text(notes, encoding="utf-8")
    _init(tmp_path)
    _init(tmp_path)
    assert _agents(tmp_path).count(MARKER_START) == 1
    uninstall_client(tmp_path, tmp_path / ".agentplane")
    assert _agents(tmp_path) == notes
