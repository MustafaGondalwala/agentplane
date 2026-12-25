"""Every entry point refuses a newer database and changes nothing (task_4f868ec39e).

The CLI, the hook, listen, doctor, the MCP tool call, the scheduler sweep and the Home list all
meet the same newer file; each one refuses it with the message, and its bytes stay the same.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import SchemaNewerError, SchemaOlderError
from agentplane.api.routes import ApiRouter
from agentplane.cli import main as cli_main
from agentplane.cli.compose import build_daemon
from agentplane.cli.listen import _wait_for_wake
from agentplane.cli.project import add_project, ensure_bearer_token
from agentplane.mcp.http import McpHttpHandler
from agentplane.scheduler.loop import DaemonScheduler
from agentplane.services.home import home_overview
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.migrations import NewerDatabaseError, schema_version
from agentplane.storage.repositories import agents as agents_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def _project(
    tmp_path: Path, name: str, newer: bool = False, older: bool = False
) -> tuple[Path, Path]:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / name
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state):
        pass
    if newer or older:
        conn = sqlite3.connect(str(database_file(state)))
        try:
            if older:
                conn.execute("ALTER TABLE tasks DROP COLUMN for_you")
                conn.execute("PRAGMA user_version = 9")
            else:
                conn.execute("PRAGMA user_version = 99")
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
    add_project(repo, project_id=name, name=name, config_path=cfg)
    return cfg, repo


def _say_yes(monkeypatch: pytest.MonkeyPatch) -> None:
    """A person at a terminal who types yes."""
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")


def _text(out: str, err: str) -> str:
    return out + err


def test_cli_commands_refuse_a_newer_database_and_keep_its_bytes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _project(tmp_path, "demo", newer=True)
    db = database_file(repo / ".agentplane")
    before = db.read_bytes()

    for argv in (["task", "list"], ["upgrade"]):
        rc = cli_main.main(["--config", str(cfg), *argv], env={}, cwd=repo)
        captured = capsys.readouterr()
        assert rc != 0, argv
        assert "99" in _text(captured.out, captured.err), argv
        assert "Traceback" not in _text(captured.out, captured.err), argv

    assert db.read_bytes() == before


def test_doctor_says_ahead_not_behind(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cfg, repo = _project(tmp_path, "demo", newer=True)

    cli_main.main(["--json", "--config", str(cfg), "doctor"], env={}, cwd=repo)
    captured = capsys.readouterr()
    text = _text(captured.out, captured.err)

    assert "ahead of this agentplane" in text
    assert "is behind" not in text


def test_the_hook_writes_the_refusal_to_stderr_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _project(tmp_path, "demo", newer=True)

    def refuse(args: Any, **_: Any) -> Any:
        raise NewerDatabaseError(99, 7)

    monkeypatch.setattr(cli_main, "_run_command", refuse)
    rc = cli_main.main(["--config", str(cfg), "hook", "claude", "PreToolUse"], env={}, cwd=repo)

    captured = capsys.readouterr()
    assert rc == 0
    assert "99" in captured.err
    assert "Traceback" not in captured.err


def test_listen_ends_with_the_message_and_exit_one(tmp_path: Path) -> None:
    _cfg, repo = _project(tmp_path, "demo", newer=True)
    state = repo / ".agentplane"
    pidfile = tmp_path / "listener.pid"
    pidfile.write_text(f"{os.getpid()}\n", encoding="utf-8")

    rc, message = _wait_for_wake(
        state,
        "worker-2",
        pidfile,
        timeout_s=0.1,
        poll_s=0.01,
        clk=lambda: START,
    )

    assert rc == 1
    assert "99" in message


def test_an_mcp_call_to_a_newer_project_is_refused_with_its_message(tmp_path: Path) -> None:
    cfg, repo = _project(tmp_path, "demo", newer=True)
    db = database_file(repo / ".agentplane")
    before = db.read_bytes()
    handler = McpHttpHandler(config_path=cfg, clock=lambda: START)

    _, body = handler.handle_http(
        "demo",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "plane_task", "arguments": {"action": "list"}},
        },
        agent_id="worker-2",
    )

    assert body["error"]["code"] == -32602
    assert "99" in body["error"]["message"]
    assert db.read_bytes() == before


def test_the_scheduler_skips_a_newer_project_and_logs_it_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cfg, repo = _project(tmp_path, "demo", newer=True)
    db = database_file(repo / ".agentplane")
    before = db.read_bytes()
    sched = DaemonScheduler(config_path=cfg, clock=lambda: START)

    with caplog.at_level("WARNING"):
        first = sched.tick_once()
        second = sched.tick_once()

    assert first["projects"]["demo"] == {"skipped": "newer_database"}
    assert second["projects"]["demo"] == {"skipped": "newer_database"}
    skips = [r for r in caplog.records if "scheduler skips project demo" in r.getMessage()]
    assert len(skips) == 1
    assert db.read_bytes() == before


def test_home_lists_the_other_project_when_one_is_newer(tmp_path: Path) -> None:
    _project(tmp_path, "broken", newer=True)
    _project(tmp_path, "current")

    overview = home_overview(
        [
            ("broken", "broken", tmp_path / "broken" / ".agentplane"),
            ("current", "current", tmp_path / "current" / ".agentplane"),
        ],
        listener_health_for=lambda _state: None,
        background_jobs=None,
        clock=lambda: START,
    )

    rows = {row["id"]: row for row in overview["projects"]}
    assert rows["broken"]["readable"] is False
    assert rows["current"]["readable"] is True


def test_the_api_names_the_newer_database_with_a_clear_error(tmp_path: Path) -> None:
    cfg, _repo = _project(tmp_path, "demo", newer=True)
    router = ApiRouter(config_path=cfg, clock=lambda: START)

    with pytest.raises(SchemaNewerError) as refused:
        router.handle("GET", "/v1/projects/demo/tasks", auth="session")

    assert refused.value.http_status == 409
    assert refused.value.cli_exit == 1
    assert "99" in refused.value.message


def test_checkpoint_writes_no_file_on_a_newer_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _project(tmp_path, "demo", newer=True)
    checkpoints = repo / ".agentplane" / "knowledge" / "checkpoints"

    rc = cli_main.main(
        ["--config", str(cfg), "--as", "dev", "checkpoint", "--module", "general", "--done", "x"],
        env={},
        cwd=repo,
    )
    captured = capsys.readouterr()

    assert rc != 0
    assert "99" in _text(captured.out, captured.err)
    assert not checkpoints.exists() or not any(checkpoints.iterdir())


def test_a_backups_file_makes_upgrade_say_so_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _say_yes(monkeypatch)
    cfg, repo = _project(tmp_path, "demo")
    state = repo / ".agentplane"
    conn = sqlite3.connect(str(database_file(state)))
    try:
        conn.execute("PRAGMA user_version = 6")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    (state / "backups").write_text("in the way", encoding="utf-8")

    rc = cli_main.main(["--config", str(cfg), "upgrade"], env={}, cwd=repo)
    captured = capsys.readouterr()
    text = _text(captured.out, captured.err)

    assert rc != 0
    assert "upgrade_failed" in text
    assert "backups is a file" in text
    assert "Traceback" not in text


def test_the_daemon_answers_a_failed_copy_with_upgrade_failed() -> None:
    from agentplane.api.errors import UpgradeFailedError
    from agentplane.api.routes import _translate_service_error
    from agentplane.storage.migrations import MigrationCopyError

    error = _translate_service_error(MigrationCopyError("could not copy the database"))

    assert isinstance(error, UpgradeFailedError)
    assert error.code == "upgrade_failed"
    assert error.http_status == 503


def test_an_mcp_write_on_an_old_database_upgrades_nothing(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    (repo / "mod.py").write_text("def main() -> None:\n    pass\n", encoding="utf-8")
    with write_connection(state) as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="ap-core",
            role="coding",
            tier="lead",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )
    add_project(repo, project_id="demo", name="demo", config_path=cfg)
    _set_schema(state, 6)
    handler = McpHttpHandler(config_path=cfg, clock=lambda: START)

    _, body = handler.handle_http(
        "demo",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "plane_knowledge",
                "arguments": {
                    "action": "propose",
                    "title": "A lesson",
                    "summary": "Nothing is upgraded.",
                    "evidence": ["mod.py:1-2"],
                },
            },
        },
        agent_id="ap-core",
    )

    assert "error" in body
    assert body["error"]["code"] == -32602
    assert "agentplane upgrade" in body["error"]["message"]
    with read_connection(state, allow_older=True) as conn:
        assert schema_version(conn) == 6


def test_task_list_on_an_old_database_names_upgrade_and_does_not_crash(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _project(tmp_path, "demo", older=True)

    rc = cli_main.main(["--config", str(cfg), "task", "list"], env={}, cwd=repo)
    captured = capsys.readouterr()
    text = _text(captured.out, captured.err)

    assert rc != 0
    assert "agentplane upgrade" in text
    assert "older" in text
    assert "Traceback" not in text
    assert "IndexError" not in text


def test_task_list_through_the_daemon_on_an_old_database_names_upgrade(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _project(tmp_path, "demo", older=True)
    runtime = build_daemon(port=0, config_path=cfg, interval_s=60.0)
    ensure_bearer_token(cfg, port=runtime.port)
    runtime.server.start_background()
    try:
        rc = cli_main.main(
            ["--config", str(cfg), "--no-fallback", "task", "list"], env={}, cwd=repo
        )
        captured = capsys.readouterr()
        text = _text(captured.out, captured.err)
    finally:
        runtime.server.stop()

    assert rc != 0
    assert "agentplane upgrade" in text
    assert "older" in text
    assert "Traceback" not in text


def test_upgrade_then_task_list_works_on_that_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _say_yes(monkeypatch)
    cfg, repo = _project(tmp_path, "demo", older=True)

    rc_up = cli_main.main(["--config", str(cfg), "upgrade"], env={}, cwd=repo)
    capsys.readouterr()
    rc = cli_main.main(["--config", str(cfg), "task", "list"], env={}, cwd=repo)
    captured = capsys.readouterr()

    assert rc_up == 0
    assert rc == 0
    assert "Traceback" not in _text(captured.out, captured.err)


def test_version_and_help_work_on_an_old_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _project(tmp_path, "demo", older=True)

    rc_version = cli_main.main(["--config", str(cfg), "--version"], env={}, cwd=repo)
    version_out = capsys.readouterr()
    rc_help = cli_main.main(["--config", str(cfg), "--help"], env={}, cwd=repo)
    help_out = capsys.readouterr()

    assert rc_version == 0
    assert "agentplane" in _text(version_out.out, version_out.err)
    assert rc_help == 0
    assert "Traceback" not in _text(help_out.out, help_out.err)


def test_upgrade_uninstall_doctor_and_self_test_are_not_refused_on_an_old_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _say_yes(monkeypatch)
    cfg, repo = _project(tmp_path, "demo", older=True)

    rc_doctor = cli_main.main(["--json", "--config", str(cfg), "doctor"], env={}, cwd=repo)
    doctor = capsys.readouterr()
    doctor_text = _text(doctor.out, doctor.err)
    rc_self = cli_main.main(["--config", str(cfg), "self-test"], env={}, cwd=repo)
    self_out = capsys.readouterr()
    rc_un = cli_main.main(["--config", str(cfg), "uninstall"], env={}, cwd=repo)
    un_out = capsys.readouterr()
    rc_up = cli_main.main(["--config", str(cfg), "upgrade"], env={}, cwd=repo)
    up_out = capsys.readouterr()

    assert rc_doctor != 0
    assert "behind" in doctor_text or "older" in doctor_text
    assert "agentplane upgrade" in doctor_text
    assert "Traceback" not in doctor_text
    assert rc_self == 0
    assert "Traceback" not in _text(self_out.out, self_out.err)
    assert rc_un == 0
    assert "Traceback" not in _text(un_out.out, un_out.err)
    assert rc_up == 0
    assert "Traceback" not in _text(up_out.out, up_out.err)


def test_listen_on_an_old_database_ends_with_the_upgrade_line(tmp_path: Path) -> None:
    _cfg, repo = _project(tmp_path, "demo", older=True)
    state = repo / ".agentplane"
    pidfile = tmp_path / "listener.pid"
    pidfile.write_text(f"{os.getpid()}\n", encoding="utf-8")

    rc, message = _wait_for_wake(
        state,
        "worker-2",
        pidfile,
        timeout_s=0.1,
        poll_s=0.01,
        clk=lambda: START,
    )

    assert rc == 1
    assert "agentplane upgrade" in message
    assert "Traceback" not in message


def test_an_mcp_call_on_an_old_database_returns_the_upgrade_line(tmp_path: Path) -> None:
    cfg, repo = _project(tmp_path, "demo")
    state = repo / ".agentplane"
    with write_connection(state) as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="worker-2",
            role="coding",
            tier="lead",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )
    conn = sqlite3.connect(str(database_file(state)))
    try:
        conn.execute("ALTER TABLE tasks DROP COLUMN for_you")
        conn.execute("PRAGMA user_version = 9")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    db = database_file(state)
    before = db.read_bytes()
    handler = McpHttpHandler(config_path=cfg, clock=lambda: START)

    _, body = handler.handle_http(
        "demo",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "plane_task", "arguments": {"action": "list"}},
        },
        agent_id="worker-2",
    )

    assert body["error"]["code"] == -32602
    assert "agentplane upgrade" in body["error"]["message"]
    assert "older" in body["error"]["message"]
    assert db.read_bytes() == before


def test_the_api_names_the_older_database_with_a_clear_error(tmp_path: Path) -> None:
    cfg, _repo = _project(tmp_path, "demo", older=True)
    router = ApiRouter(config_path=cfg, clock=lambda: START)

    with pytest.raises(SchemaOlderError) as refused:
        router.handle("GET", "/v1/projects/demo/tasks", auth="session")

    assert refused.value.http_status == 409
    assert "agentplane upgrade" in refused.value.message


def test_home_lists_the_other_project_when_one_is_older(tmp_path: Path) -> None:
    _project(tmp_path, "broken", older=True)
    _project(tmp_path, "current")

    overview = home_overview(
        [
            ("broken", "broken", tmp_path / "broken" / ".agentplane"),
            ("current", "current", tmp_path / "current" / ".agentplane"),
        ],
        listener_health_for=lambda _state: None,
        background_jobs=None,
        clock=lambda: START,
    )

    rows = {row["id"]: row for row in overview["projects"]}
    assert rows["broken"]["readable"] is False
    assert rows["current"]["readable"] is True


def test_the_scheduler_does_not_crash_on_an_older_project(tmp_path: Path) -> None:
    cfg, _repo = _project(tmp_path, "demo", older=True)
    sched = DaemonScheduler(config_path=cfg, clock=lambda: START)

    first = sched.tick_once()

    assert "demo" in first["projects"]
    assert "error" not in first["projects"]["demo"]


def _set_schema(state: Path, version: int) -> None:
    conn = sqlite3.connect(str(database_file(state)))
    try:
        conn.execute(f"PRAGMA user_version = {int(version)}")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
