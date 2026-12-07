"""Tests for the unified ``agentplane`` CLI, listener pidfile adapter, and runtime hooks."""

from __future__ import annotations

import io
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.listen import FileListenerHealth, listener_pid_path, run_listener
from agentplane.cli.main import main
from agentplane.runtimes.hook_events import handle_hook

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def _run_json(
    argv: list[str],
    *,
    env: dict[str, str],
    cwd: Path,
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, dict[str, Any]]:
    rc = main(["--json", *argv], env=env, cwd=cwd, clock=lambda: START)
    captured = capsys.readouterr()
    stream = captured.out if rc == 0 else captured.err
    return rc, json.loads(stream.strip().splitlines()[-1])


def test_cli_exit_codes_66_and_65(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    rc66, err66 = _run_json(["whoami"], env={}, cwd=empty, capsys=capsys)
    assert rc66 == 66
    assert err66["ok"] is False
    assert err66["project"] is None
    assert err66["error"]["code"] == "project_required"

    repo_a = tmp_path / "a"
    repo_b = tmp_path / "b"
    (repo_a / ".agentplane").mkdir(parents=True)
    (repo_b / ".agentplane").mkdir(parents=True)
    rc65, err65 = _run_json(
        ["--project", str(repo_a), "whoami"],
        env={"AGENT_PLANE_DIR": str(repo_b / ".agentplane")},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc65 == 65
    assert err65["error"]["code"] == "project_mismatch"


def test_cli_end_to_end_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    repo.mkdir()
    env: dict[str, str] = {}

    rc, init_out = _run_json(
        ["--config", str(cfg), "init", str(repo), "--id", "demo"],
        env=env,
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    assert init_out["project"]["id"] == "demo"

    assert _run_json(["--config", str(cfg), "doctor"], env=env, cwd=repo, capsys=capsys)[0] == 0
    assert _run_json(["--config", str(cfg), "whoami"], env=env, cwd=repo, capsys=capsys)[0] == 0

    for aid, tier in (("master", "master"), ("ap-core", "lead")):
        rc_r, _ = _run_json(
            ["--config", str(cfg), "agent", "register", "--id", aid, "--tier", tier],
            env=env,
            cwd=repo,
            capsys=capsys,
        )
        assert rc_r == 0

    rc_hb_bad, _ = _run_json(
        ["--config", str(cfg), "--as", "ap-core", "agent", "heartbeat", "--status", "done"],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_hb_bad == 1

    assert (
        _run_json(
            ["--config", str(cfg), "--as", "ap-core", "agent", "heartbeat", "--status", "busy"],
            env=env,
            cwd=repo,
            capsys=capsys,
        )[0]
        == 0
    )

    rc_ask, ask_out = _run_json(
        ["--config", str(cfg), "--as", "master", "ask", "--to", "ap-core", "--question", "hi?"],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_ask == 0
    tid = ask_out["result"]["thread_id"]

    assert (
        _run_json(
            [
                "--config",
                str(cfg),
                "--as",
                "ap-core",
                "reply",
                "--thread",
                tid,
                "--status",
                "answered",
                "--body",
                "hello",
            ],
            env=env,
            cwd=repo,
            capsys=capsys,
        )[0]
        == 0
    )

    rc_sync, sync_out = _run_json(
        ["--config", str(cfg), "--as", "ap-core", "sync", "--advance"],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_sync == 0
    assert "unread_count" in sync_out["result"]

    assert _run_json(["--config", str(cfg), "status"], env=env, cwd=repo, capsys=capsys)[0] == 0
    assert (
        _run_json(["--config", str(cfg), "task", "board"], env=env, cwd=repo, capsys=capsys)[0] == 0
    )

    monkeypatch.setattr(sys, "stdin", io.StringIO('{"session_id": "s1", "tool_name": "Read"}'))
    rc_hk, hk_out = _run_json(
        ["--config", str(cfg), "hook", "claude", "PreToolUse"],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_hk == 0
    assert hk_out["result"]["recorded"] is True

    # Additional CLI subcommands
    assert (
        _run_json(["--config", str(cfg), "agent", "list"], env=env, cwd=repo, capsys=capsys)[0] == 0
    )
    assert (
        _run_json(
            ["--config", str(cfg), "bind", "--agent", "ap-core", "--session", "s1"],
            env=env,
            cwd=repo,
            capsys=capsys,
        )[0]
        == 0
    )
    assert (
        _run_json(["--config", str(cfg), "thread", "list"], env=env, cwd=repo, capsys=capsys)[0]
        == 0
    )
    assert (
        _run_json(
            ["--config", str(cfg), "thread", "show", "--id", tid], env=env, cwd=repo, capsys=capsys
        )[0]
        == 0
    )
    assert (
        _run_json(
            ["--config", str(cfg), "--as", "master", "thread", "close", "--id", tid],
            env=env,
            cwd=repo,
            capsys=capsys,
        )[0]
        == 0
    )
    assert (
        _run_json(
            ["--config", str(cfg), "--as", "ap-core", "ticket", "raise-concern", "--title", "c1"],
            env=env,
            cwd=repo,
            capsys=capsys,
        )[0]
        == 0
    )
    assert (
        _run_json(["--config", str(cfg), "ticket", "list"], env=env, cwd=repo, capsys=capsys)[0]
        == 0
    )
    assert (
        _run_json(["--config", str(cfg), "task", "list"], env=env, cwd=repo, capsys=capsys)[0] == 0
    )
    assert (
        _run_json(
            ["--config", str(cfg), "task", "pending-gates"], env=env, cwd=repo, capsys=capsys
        )[0]
        == 0
    )
    assert (
        _run_json(
            [
                "--config",
                str(cfg),
                "--as",
                "ap-core",
                "bus",
                "publish",
                "--to",
                "all",
                "--kind",
                "chat.note",
                "--summary",
                "hi",
            ],
            env=env,
            cwd=repo,
            capsys=capsys,
        )[0]
        == 0
    )
    assert (
        _run_json(
            ["--config", str(cfg), "settings", "set", "foo", "bar"],
            env=env,
            cwd=repo,
            capsys=capsys,
        )[0]
        == 0
    )
    assert (
        _run_json(["--config", str(cfg), "settings", "show"], env=env, cwd=repo, capsys=capsys)[0]
        == 0
    )
    assert (
        _run_json(["--config", str(cfg), "project", "list"], env=env, cwd=repo, capsys=capsys)[0]
        == 0
    )
    assert (
        _run_json(
            ["--config", str(cfg), "project", "remove", "demo"], env=env, cwd=repo, capsys=capsys
        )[0]
        == 0
    )


def test_file_listener_health_and_run_listener(tmp_path: Path) -> None:
    sdir = tmp_path / ".agentplane"
    sdir.mkdir()
    lh = FileListenerHealth(sdir)
    assert lh.state("ap-core")["health"] == "down"

    # Live PID -> up
    pidfile = listener_pid_path(sdir, "ap-core")
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    pidfile.write_text(f"{os.getpid()}\n", encoding="utf-8")
    assert lh.state("ap-core")["health"] == "up"

    # Dead PID -> down with down_since mtime
    pidfile.write_text("99999999\n", encoding="utf-8")
    dead_state = lh.state("ap-core")
    assert dead_state["health"] == "down"
    assert isinstance(dead_state["down_since"], str)

    # run_listener timeout -> exit 2
    rc, msg = run_listener(sdir, "ap-core", timeout_s=0.05, poll_s=0.01, clock=lambda: START)
    assert rc == 2
    assert "timeout" in msg

    # handle_hook direct check
    assert handle_hook("cursor", "preToolUse", {"toolName": "Bash"}, state_dir=sdir) is True
