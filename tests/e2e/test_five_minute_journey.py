"""A5: PRD five-minute success metric — two chats ask/ack/answer/close.

Uses the real CLI entrypoint against a temp project. ``init --yes`` is accepted
when A2 has landed; until then the journey calls ``init`` without ``--yes``.
Daemon lifecycle uses ``build_daemon(...).start_background()`` (A3 ``serve
--detach`` stand-in). Soft wall-clock budget: 300 seconds.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.compose import DaemonRuntime
from agentplane.cli.main import build_parser, main

from .conftest import PROJECT_ID, PROJECT_NAME

START = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def _supports_init_yes() -> bool:
    """True once A2 teaches ``init`` to accept ``--yes``."""
    parser = build_parser()
    try:
        parser.parse_args(["init", ".", "--yes"])
    except SystemExit:
        return False
    return True


def _cfg_prefix(cfg: Path) -> list[str]:
    """Global flags: isolated config + explicit project id (K14)."""
    return ["--config", str(cfg), "--project", PROJECT_ID]


def _run_json(
    argv: list[str],
    *,
    env: dict[str, str],
    cwd: Path,
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, dict[str, Any], str]:
    rc = main(["--json", *argv], env=env, cwd=cwd, clock=lambda: START)
    captured = capsys.readouterr()
    stream = captured.out if rc == 0 else captured.err
    line = stream.strip().splitlines()[-1] if stream.strip() else "{}"
    body = json.loads(line)
    return rc, body, stream


def _assert_project_named(body: dict[str, Any], *, step: str) -> None:
    project = body.get("project")
    assert isinstance(project, dict), f"{step}: missing project envelope"
    assert project.get("id") == PROJECT_ID, f"{step}: project id"
    assert project.get("name") == PROJECT_NAME, f"{step}: project name {project!r}"


def test_five_minute_two_chats_ask_answer(
    e2e_workspace: dict[str, object],
    e2e_daemon: DaemonRuntime,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Fresh repo → init → daemon → two chats register/ask/ack-ETA/answer/close."""
    started = time.monotonic()
    repo = e2e_workspace["repo"]
    cfg = e2e_workspace["cfg"]
    env = e2e_workspace["env"]
    assert isinstance(repo, Path)
    assert isinstance(cfg, Path)
    assert isinstance(env, dict)
    assert e2e_daemon.port > 0

    g = _cfg_prefix(cfg)
    init_argv = [*g, "init", str(repo), "--id", PROJECT_ID, "--name", PROJECT_NAME]
    if _supports_init_yes():
        init_argv.append("--yes")

    rc, init_out, _ = _run_json(init_argv, env=env, cwd=repo.parent, capsys=capsys)
    assert rc == 0, init_out
    _assert_project_named(init_out, step="init")
    assert init_out["result"]["id"] == PROJECT_ID
    assert init_out["result"]["name"] == PROJECT_NAME

    # Register master first so lead parents resolve.
    for aid, tier, parent in (
        ("master", "master", None),
        ("chat-a", "lead", "master"),
        ("chat-b", "lead", "master"),
    ):
        argv = [*g, "agent", "register", "--id", aid, "--tier", tier, "--role", "coding"]
        if parent:
            argv.extend(["--parent", parent])
        rc_r, reg_out, _ = _run_json(argv, env=env, cwd=repo, capsys=capsys)
        assert rc_r == 0, reg_out
        _assert_project_named(reg_out, step=f"register {aid}")

    rc_ask, ask_out, _ = _run_json(
        [*g, "--as", "chat-a", "ask", "--to", "chat-b", "--question", "ping from five-minute e2e?"],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_ask == 0, ask_out
    _assert_project_named(ask_out, step="ask")
    thread_id = ask_out["result"]["thread_id"]
    assert thread_id

    rc_ack, ack_out, _ = _run_json(
        [
            *g,
            "--as",
            "chat-b",
            "reply",
            "--thread",
            thread_id,
            "--status",
            "working",
            "--eta",
            "5",
            "--body",
            "working on it",
        ],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_ack == 0, ack_out
    _assert_project_named(ack_out, step="ack working+ETA")

    rc_ans, ans_out, _ = _run_json(
        [
            *g,
            "--as",
            "chat-b",
            "reply",
            "--thread",
            thread_id,
            "--status",
            "answered",
            "--body",
            "pong",
        ],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_ans == 0, ans_out
    _assert_project_named(ans_out, step="answer")

    rc_close, close_out, _ = _run_json(
        [
            *g,
            "--as",
            "chat-a",
            "thread",
            "close",
            "--id",
            thread_id,
            "--note",
            "five-minute done",
        ],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_close == 0, close_out
    _assert_project_named(close_out, step="close")

    # Text banner still names the project (K14).
    rc_txt = main(
        [*g, "--as", "chat-a", "sync"],
        env=env,
        cwd=repo,
        clock=lambda: START,
    )
    text = capsys.readouterr().out
    assert rc_txt == 0
    assert f"project: {PROJECT_NAME}" in text or PROJECT_NAME in text

    elapsed = time.monotonic() - started
    assert elapsed < 300.0, f"five-minute journey took {elapsed:.1f}s"
