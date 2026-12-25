"""Only ``agentplane upgrade`` changes a database's version, after a person types yes."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

from agentplane.cli import main as cli_main
from agentplane.cli.project import add_project
from agentplane.storage import migrations
from agentplane.storage.db import BACKUP_BEFORE_UPGRADE, database_file, write_connection


def _project(tmp_path: Path) -> tuple[list[str], Path]:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane"):
        pass
    add_project(repo, project_id="demo", name="demo", config_path=cfg)
    return ["--config", str(cfg)], repo


def _run(argv: list[str], repo: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    try:
        rc = cli_main.main(argv, env={}, cwd=repo)
    except SystemExit as stop:  # argparse refuses an unknown option this way
        rc = int(stop.code or 0)
    captured = capsys.readouterr()
    return rc, captured.out + captured.err


def _version(repo: Path) -> int:
    conn = sqlite3.connect(str(database_file(repo / ".agentplane")))
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def _make_older(repo: Path) -> None:
    conn = sqlite3.connect(str(database_file(repo / ".agentplane")))
    try:
        conn.execute("ALTER TABLE tasks DROP COLUMN for_you")
        conn.execute("PRAGMA user_version = 9")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


def test_a_newer_program_sending_a_reply_leaves_the_version_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, repo = _project(tmp_path)
    for agent in ("a", "b"):
        register = [*cfg, "--as", agent, "agent", "register", "--id", agent, "--role", "coding"]
        assert _run(register, repo, capsys)[0] == 0
    asked = _run([*cfg, "--as", "a", "ask", "--to", "b", "--question", "ready?"], repo, capsys)
    thread = next(word for word in asked[1].split() if word.startswith("ask_"))
    before = migrations.LATEST_VERSION
    extra = migrations.Migration(before + 1, lambda conn: None)
    monkeypatch.setattr(migrations, "MIGRATIONS", (*migrations.MIGRATIONS, extra))
    monkeypatch.setattr(migrations, "LATEST_VERSION", before + 1)

    reply = [*cfg, "--as", "b", "reply", "--thread", thread, "--status", "answered", "--body", "y"]
    rc, text = _run(reply, repo, capsys)

    assert rc != 0
    assert "run agentplane upgrade in a terminal" in text
    assert "Traceback" not in text
    assert _version(repo) == before


def test_without_a_terminal_nothing_upgrades(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, repo = _project(tmp_path)
    _make_older(repo)
    before = database_file(repo / ".agentplane").read_bytes()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    # init looks at the port first, and must never start a real daemon from a test.
    monkeypatch.setattr(cli_main, "port_blocked", lambda *_args: None)
    monkeypatch.setattr(cli_main, "start_detached", lambda **_kwargs: pytest.fail("started"))

    rc, text = _run([*cfg, "upgrade"], repo, capsys)
    rc_yes, _ = _run([*cfg, "upgrade", "--yes"], repo, capsys)
    rc_init, text_init = _run([*cfg, "init", str(repo), "--yes", "--no-autostart"], repo, capsys)

    assert rc != 0 and "not a terminal" in text
    assert rc_yes == 64  # no such option: nothing skips the question
    assert rc_init != 0 and "agentplane upgrade" in text_init
    assert database_file(repo / ".agentplane").read_bytes() == before
    assert not (repo / "AGENTS.md").exists()


@pytest.mark.parametrize("typed", ["", "y", "no"])
def test_any_answer_but_yes_changes_nothing(
    typed: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg, repo = _project(tmp_path)
    _make_older(repo)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: typed)

    rc, _ = _run([*cfg, "upgrade"], repo, capsys)

    assert rc != 0
    assert _version(repo) == 9


def test_typing_yes_upgrades_the_named_database_and_keeps_a_copy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, repo = _project(tmp_path)
    _make_older(repo)
    asked: list[str] = []
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: asked.append(prompt) or "yes")

    rc, _ = _run([*cfg, "upgrade"], repo, capsys)

    assert rc == 0
    assert str(database_file((repo / ".agentplane").resolve())) in asked[0]
    assert _version(repo) == migrations.LATEST_VERSION
    assert (repo / ".agentplane" / BACKUP_BEFORE_UPGRADE).is_file()
