"""Tests for the unified ``agentplane`` CLI, listener pidfile adapter, and runtime hooks."""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import shutil
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import pytest
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

from agentplane.cli.compose import build_daemon
from agentplane.cli.listen import FileListenerHealth, listener_pid_path, run_listener
from agentplane.cli.main import build_parser, main
from agentplane.cli.project import add_project, ensure_bearer_token
from agentplane.embeddings import StubEmbeddingProvider
from agentplane.runtimes.hook_events import handle_hook
from agentplane.services.checkpoints import list_checkpoints
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.migrations import LATEST_VERSION
from agentplane.storage.repositories import workflow as workflow_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _stub_daemon_start(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """init must not bind port 8766. Detach itself is tested in test_compose_serve.py."""
    unit = tmp_path / "LaunchAgents" / "com.agentplane.daemon.plist"

    def _install(**kwargs: object) -> dict[str, object]:
        unit.parent.mkdir(parents=True, exist_ok=True)
        config = kwargs.get("config_path")
        argument = f"<string>--config</string><string>{config}</string>" if config else ""
        unit.write_text(
            f"<plist><dict><key>ProgramArguments</key><array>{argument}</array></dict></plist>",
            encoding="utf-8",
        )
        return {"ok": True, "kind": "test", "path": str(unit)}

    def _uninstall(**_kwargs: object) -> dict[str, object]:
        removed: list[str] = []
        if unit.is_file():
            unit.unlink()
            removed.append(str(unit))
        return {"ok": True, "kind": "test", "removed": removed}

    monkeypatch.setattr(
        "agentplane.cli.main.start_detached",
        lambda **_kwargs: {
            "ok": True,
            "already": False,
            "pid": None,
            "detail": "daemon start skipped in unit tests",
            "next": None,
        },
    )
    # The real default port may be busy on the machine running the tests.
    monkeypatch.setattr("agentplane.cli.main.port_blocked", lambda _port, _config: None)
    # A person at a terminal: without one, init installs no login item.
    monkeypatch.setattr("agentplane.cli.main._at_terminal", lambda: True)
    monkeypatch.setattr("agentplane.cli.main.install_autostart", _install)
    monkeypatch.setattr("agentplane.cli.main.uninstall_autostart", _uninstall)
    monkeypatch.setattr(
        "agentplane.cli.main.autostart_paths",
        lambda: {"launchd": unit, "systemd": tmp_path / "unit.service"},
    )
    monkeypatch.setattr("agentplane.cli.main.platform.system", lambda: "Darwin")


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
        ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
        env=env,
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    assert init_out["project"]["id"] == "demo"

    rc_doc, doc = _run_json(["--config", str(cfg), "doctor"], env=env, cwd=repo, capsys=capsys)
    assert rc_doc == 1
    assert "agentplane serve --detach" in doc["error"]["message"]
    assert _run_json(["--config", str(cfg), "whoami"], env=env, cwd=repo, capsys=capsys)[0] == 0

    # Only the human may make a master: these two run as at an interactive terminal.
    with monkeypatch.context() as patch:
        patch.setattr(sys.stdin, "isatty", lambda: True)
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

    monkeypatch.setattr(sys, "stdin", io.StringIO('{"session_id": "s1"}'))
    rc_stop, stop_out = _run_json(
        ["--config", str(cfg), "hook", "cursor", "stop"],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_stop == 0
    assert stop_out["result"]["recorded"] is True
    assert "checkpoint" in stop_out["result"]["reminder"]

    # Additional CLI subcommands
    assert (
        _run_json(["--config", str(cfg), "agent", "list"], env=env, cwd=repo, capsys=capsys)[0] == 0
    )
    rc_bind, bind_out = _run_json(
        ["--config", str(cfg), "bind", "--agent", "ap-core", "--session", "s1"],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_bind == 0
    assert "text" in bind_out["result"]["pack"]
    assert "tokens" in bind_out["result"]["pack"]

    # A session that ends with work open leaves a handover; an unknown session does not.
    assert (
        _run_json(
            [
                *["--config", str(cfg), "--as", "master"],
                *["ask", "--to", "ap-core", "--question", "Which parser?"],
            ],
            env=env,
            cwd=repo,
            capsys=capsys,
        )[0]
        == 0
    )
    for session in ("nobody", "s1"):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": session})))
        rc_end, _ = _run_json(
            ["--config", str(cfg), "hook", "claude", "SessionEnd"],
            env=env,
            cwd=repo,
            capsys=capsys,
        )
        assert rc_end == 0
    handovers = list_checkpoints(repo, agent="ap-core")
    assert len(handovers) == 1
    assert any("Which parser?" in item for item in handovers[0].next)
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
    for extra in (["--channel", "gate", "--kind", "note"], ["--kind", "gate.approved"]):
        forged = ["--config", str(cfg), "--as", "ap-core", "bus", "publish", "--to", "all"]
        code, _ = _run_json([*forged, *extra, "--summary", "s"], env=env, cwd=repo, capsys=capsys)
        assert code != 0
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


def test_register_pack_session_start_and_checkpoint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    repo.mkdir()
    env: dict[str, str] = {}
    assert (
        _run_json(
            ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
            env=env,
            cwd=tmp_path,
            capsys=capsys,
        )[0]
        == 0
    )
    (repo / "AGENTS.md").write_text("Follow the rules.\n", encoding="utf-8")
    modules = repo / ".agentplane" / "modules.toml"
    modules.write_text(
        '[modules.cards]\ntitle="Cards"\nrole="coding"\nlead="ada"\n'
        'summary="Card rules."\npaths=["src/cards.py"]\ndocs=["docs/cards.md"]\n'
        'entry=["src/cards.py"]\ntests=["tests/test_cards.py"]\n'
        'outputs=["src/cards.py"]\nscopes=["api"]\n',
        encoding="utf-8",
    )
    rc_reg, reg = _run_json(
        [
            "--config",
            str(cfg),
            "agent",
            "register",
            "--id",
            "worker-1",
            "--role",
            "coding",
            "--module",
            "cards",
        ],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_reg == 0
    assert "lead: ada" in reg["result"]["pack"]["text"]
    assert (
        _run_json(
            ["--config", str(cfg), "bind", "--agent", "worker-1", "--session", "sess-1"],
            env=env,
            cwd=repo,
            capsys=capsys,
        )[0]
        == 0
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"session_id": "sess-1"}'))
    rc_start, start = _run_json(
        ["--config", str(cfg), "hook", "cursor", "sessionStart"],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_start == 0
    assert start["result"]["recorded"] is True
    assert "text" in start["result"]["pack"]
    assert start["result"]["additional_context"] == start["result"]["pack"]["text"]
    rc_ctx, ctx = _run_json(
        ["--config", str(cfg), "--as", "worker-1", "context", "--module", "cards"],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_ctx == 0
    assert "lead: ada" in ctx["result"]["text"]
    quiz = repo / ".agentplane" / "quiz.toml"
    quiz.write_text(
        "".join(
            f'[[modules.cards.questions]]\nid = "q{n}"\nask = "Who leads?"\n'
            f'expect = ["ada"]\nsource = ".agentplane/modules.toml"\n'
            for n in range(10)
        ),
        encoding="utf-8",
    )
    base = ["--config", str(cfg), "quiz"]
    rc_quiz, scored = _run_json(base, env=env, cwd=repo, capsys=capsys)
    assert rc_quiz == 0
    assert scored["result"]["mode"] == "coverage"
    assert scored["result"]["modules"][0]["score"] == 10
    rc_show, shown = _run_json([*base, "--print"], env=env, cwd=repo, capsys=capsys)
    assert rc_show == 0
    assert "expect" not in shown["result"]["modules"][0]["questions"][0]
    answers = repo / "answers.json"
    answers.write_text('{"cards": {"q0": "ada"}}', encoding="utf-8")
    # A failed score is a result on stdout with exit code 1, not an error.
    graded_argv = ["--json", *base, "--quiz", str(quiz), "--answers", str(answers)]
    assert main(graded_argv, env=env, cwd=repo, clock=lambda: START) == 1
    graded = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert graded["result"]["modules"][0]["score"] == 1
    rc_cp, cp = _run_json(
        [
            "--config",
            str(cfg),
            "--as",
            "worker-1",
            "checkpoint",
            "--module",
            "cards",
            "--done",
            "Shipped pack",
            "--next",
            "Wire CLI",
        ],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_cp == 0
    assert cp["result"]["module"] == "cards"
    assert (repo / cp["result"]["path"]).is_file()
    rc_res, resumed = _run_json(
        ["--config", str(cfg), "resume", "--module", "cards"],
        env=env,
        cwd=repo,
        capsys=capsys,
    )
    assert rc_res == 0
    assert resumed["result"][0]["summary"].startswith("Shipped pack")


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

    # down_since is when the listener exited, not when it started
    started = time.time()
    rc, _ = run_listener(sdir, "ap-core", timeout_s=0.3, poll_s=0.01, clock=lambda: START)
    assert rc == 2
    assert pidfile.stat().st_mtime >= started + 0.25

    # handle_hook direct check
    assert handle_hook("cursor", "preToolUse", {"toolName": "Bash"}, state_dir=sdir) is True


def test_serve_upgrade_uninstall_master_and_self_test(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, list[str]] = {}

    def _fake_serve(argv: list[str] | None = None) -> int:
        captured["argv"] = list(argv or [])
        return 0

    monkeypatch.setattr("agentplane.cli.main.serve_main", _fake_serve)
    assert main(["serve", "--port", "9", "--interval", "4", "--rotate"]) == 0
    assert captured["argv"] == ["--port", "9", "--interval", "4.0", "--rotate"]
    assert main(["serve", "--detach", "--restart"]) == 0
    assert captured["argv"] == ["--interval", "10.0", "--detach", "--restart"]

    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    repo.mkdir()
    # No client files here: the uninstall below removes only what this test writes.
    with monkeypatch.context() as patch:
        patch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
        rc, _init = _run_json(
            ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
            env={},
            cwd=tmp_path,
            capsys=capsys,
        )
    assert rc == 0
    rc_up, upgraded = _run_json(["--config", str(cfg), "upgrade"], env={}, cwd=repo, capsys=capsys)
    assert rc_up == 0
    assert upgraded["result"]["schema_version"] == LATEST_VERSION

    rc_self, self_test = _run_json(["self-test"], env={}, cwd=tmp_path, capsys=capsys)
    assert rc_self == 0
    assert self_test["result"]["ok"] is True

    mcp = repo / ".cursor" / "mcp.json"
    mcp.parent.mkdir(parents=True)
    mcp.write_text('{"mcpServers": {"agentplane": {}}}\n', encoding="utf-8")
    unrelated = repo / ".claude" / "settings.json"
    unrelated.parent.mkdir(parents=True, exist_ok=True)
    unrelated.write_text('{"hooks": {}}\n', encoding="utf-8")
    rc_un, removed = _run_json(["--config", str(cfg), "uninstall"], env={}, cwd=repo, capsys=capsys)
    assert rc_un == 0
    assert removed["result"]["removed"] == [".cursor/mcp.json"]
    assert removed["result"]["purged"] is False
    assert not mcp.exists()
    assert unrelated.is_file()

    for sub in ("intake", "scope-check", "tick", "controller"):
        rc_m, _body = _run_json(
            ["--config", str(cfg), "--as", "master", "master", sub],
            env={},
            cwd=repo,
            capsys=capsys,
        )
        assert rc_m == 0


def test_upgrade_refuses_unknown_project_and_missing_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "config.toml"
    empty = tmp_path / "empty"
    empty.mkdir()
    rc_unknown, unknown = _run_json(
        ["--config", str(cfg), "upgrade", "--project", "nosuch"],
        env={},
        cwd=empty,
        capsys=capsys,
    )
    assert rc_unknown != 0
    assert "unknown project" in unknown["error"]["message"]
    assert not (empty / "nosuch").exists()

    bare = tmp_path / "bare"
    bare.mkdir()
    rc_bare, missing = _run_json(
        ["--config", str(cfg), "upgrade", "--project", str(bare)],
        env={},
        cwd=empty,
        capsys=capsys,
    )
    assert rc_bare != 0
    assert "no database to upgrade" in missing["error"]["message"]
    assert f"'{bare}'" in missing["error"]["message"]
    assert "agentplane init" in missing["error"]["message"]
    assert "--no-autostart" in missing["error"]["message"]
    assert not (bare / ".agentplane").exists()
    assert not (empty / ".agentplane").exists()
    printed = missing["error"]["message"].split("next: ", 1)[1]
    init_argv = shlex.split(printed)
    assert init_argv[0] == "agentplane"
    with monkeypatch.context() as patch:
        patch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
        rc_fix, _fixed = _run_json(
            ["--config", str(cfg), *init_argv[1:], "--no-scan"],
            env={},
            cwd=empty,
            capsys=capsys,
        )
    assert rc_fix == 0
    assert (bare / ".agentplane" / "plane.db").is_file()
    assert not (empty / ".agentplane").exists()

    repo = tmp_path / "demo"
    repo.mkdir()
    with monkeypatch.context() as patch:
        patch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
        rc_init, _init = _run_json(
            ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
            env={},
            cwd=tmp_path,
            capsys=capsys,
        )
    assert rc_init == 0
    rc_id, by_id = _run_json(
        ["--config", str(cfg), "upgrade", "--project", "demo"],
        env={},
        cwd=empty,
        capsys=capsys,
    )
    assert rc_id == 0
    assert by_id["result"]["schema_version"] == LATEST_VERSION
    rc_path, by_path = _run_json(
        ["--config", str(cfg), "upgrade", "--project", str(repo)],
        env={},
        cwd=empty,
        capsys=capsys,
    )
    assert rc_path == 0
    assert by_path["result"]["schema_version"] == LATEST_VERSION


def test_write_commands_refuse_unknown_project_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "config.toml"
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(empty)
    for argv in (
        [
            "--config",
            str(cfg),
            "agent",
            "register",
            "--id",
            "x",
            "--role",
            "coding",
            "--project",
            "nosuch",
        ],
        ["--config", str(cfg), "bind", "--agent", "x", "--session", "s", "--project", "nosuch"],
        [
            "--config",
            str(cfg),
            "settings",
            "set",
            "notify.desktop",
            "off",
            "--project",
            "nosuch",
        ],
    ):
        rc, err = _run_json(argv, env={}, cwd=empty, capsys=capsys)
        assert rc != 0
        assert "unknown project" in err["error"]["message"]
        assert not (empty / "nosuch").exists()

    repo = tmp_path / "demo"
    repo.mkdir()
    with monkeypatch.context() as patch:
        patch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
        rc_init, _init = _run_json(
            ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
            env={},
            cwd=tmp_path,
            capsys=capsys,
        )
    assert rc_init == 0
    rc_id, by_id = _run_json(
        [
            "--config",
            str(cfg),
            "agent",
            "register",
            "--id",
            "z",
            "--role",
            "coding",
            "--project",
            "demo",
        ],
        env={},
        cwd=empty,
        capsys=capsys,
    )
    assert rc_id == 0
    assert by_id["result"]["agent_id"] == "z"


def test_no_fallback_exits_67_when_daemon_is_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    repo.mkdir()
    assert (
        _run_json(
            ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
            env={},
            cwd=tmp_path,
            capsys=capsys,
        )[0]
        == 0
    )
    ensure_bearer_token(cfg, port=1)
    rc, err = _run_json(
        [
            "--config",
            str(cfg),
            "--no-fallback",
            "--as",
            "master",
            "ask",
            "--to",
            "ap-core",
            "--question",
            "up?",
        ],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc == 67
    assert err["ok"] is False
    assert err["error"]["code"] == "daemon_unreachable"


class _StubDaemon(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/v1/health":
            self._send(200, {"status": "ok"})
            return
        if path == "/v1/projects/demo/threads":
            self._send(200, {"threads": [{"thread_id": "th1"}]})
            return
        if path == "/v1/projects/demo/threads/th1":
            self._send(200, {"thread": {"thread_id": "th1", "status": "open"}})
            return
        if path == "/v1/projects/demo/settings":
            self._send(200, {"settings": {"qa_agent": "ap-qa"}})
            return
        if path == "/v1/projects/demo/tasks":
            self._send(200, {"tasks": []})
            return
        if path == "/v1/projects/demo/agents":
            self._send(200, {"agents": []})
            return
        if path == "/v1/projects/demo/controller":
            self._send(200, {"controller": {"items": []}})
            return
        self._send(404, {"error": {"code": "not_found", "message": path, "details": {}}})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length)
        server = self.server
        if isinstance(server, ThreadingHTTPServer):
            posts = getattr(server, "posts", None)
            if isinstance(posts, list):
                posts.append(self.path)
        if self.path.endswith("/replies"):
            self._send(
                422, {"error": {"code": "ack_required", "message": "eta required", "details": {}}}
            )
            return
        self._send(200, {"thread": {"thread_id": "from-http", "status": "open"}})
        del raw

    def _send(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt: str, *args: object) -> None:
        return


class _StubServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        """Skip the slow ``socket.getfqdn`` lookup ``HTTPServer`` does on some macOS hosts."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", int(self.server_address[1])


def test_http_first_client_uses_daemon_when_it_is_up(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    httpd = _StubServer(("127.0.0.1", 0), _StubDaemon)
    httpd.posts = []  # type: ignore[attr-defined]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = tmp_path / "config.toml"
        repo = tmp_path / "demo"
        repo.mkdir()
        assert (
            _run_json(
                [
                    *["--config", str(cfg), "init", "--yes", "--no-autostart"],
                    *[str(repo), "--id", "demo"],
                ],
                env={},
                cwd=tmp_path,
                capsys=capsys,
            )[0]
            == 0
        )
        ensure_bearer_token(cfg, port=int(httpd.server_address[1]))
        rc, body = _run_json(
            [
                "--config",
                str(cfg),
                "--as",
                "master",
                "ask",
                "--to",
                "ap-core",
                "--question",
                "ping",
            ],
            env={},
            cwd=repo,
            capsys=capsys,
        )
        assert rc == 0
        assert body["result"]["thread_id"] == "from-http"
        assert httpd.posts == ["/v1/projects/demo/threads"]  # type: ignore[attr-defined]

        rc_reply, err = _run_json(
            [
                "--config",
                str(cfg),
                "--as",
                "ap-core",
                "reply",
                "--thread",
                "th1",
                "--status",
                "working",
                "--body",
                "on it",
            ],
            env={},
            cwd=repo,
            capsys=capsys,
        )
        assert rc_reply == 1
        assert err["error"]["code"] == "ack_required"

        for argv in (
            ["--config", str(cfg), "thread", "list"],
            ["--config", str(cfg), "thread", "show", "--id", "th1"],
            ["--config", str(cfg), "settings", "show"],
            ["--config", str(cfg), "task", "list"],
            ["--config", str(cfg), "agent", "list"],
            ["--config", str(cfg), "master", "controller"],
        ):
            rc_cmd, _payload = _run_json(argv, env={}, cwd=repo, capsys=capsys)
            assert rc_cmd == 0
    finally:
        httpd.shutdown()
        thread.join(timeout=3)
        httpd.server_close()


# Minimum argv that parse_args accepts for every subcommand. Global flags are inserted around these.
_SUBCOMMANDS: list[list[str]] = [
    ["init"],
    ["scan"],
    ["index"],
    ["search", "query"],
    ["search-eval", "queries.jsonl"],
    ["project", "list"],
    ["project", "add", "repo"],
    ["project", "remove", "demo"],
    ["whoami"],
    ["join", "--role", "coding"],
    ["serve"],
    ["upgrade"],
    ["uninstall"],
    ["self-test"],
    ["master", "intake"],
    ["master", "scope-check"],
    ["master", "tick"],
    ["master", "controller"],
    ["bind", "--agent", "a", "--session", "s"],
    ["agent", "register", "--id", "a"],
    ["agent", "list"],
    ["agent", "heartbeat", "--status", "idle"],
    ["checkpoint", "--module", "cards", "--done", "x"],
    ["resume", "--module", "cards"],
    ["context", "--module", "cards"],
    ["knowledge", "needs-review"],
    ["knowledge", "sweep-evidence"],
    ["knowledge", "queue"],
    ["knowledge", "log"],
    ["knowledge", "keep", "--id", "a", "--rule", "r", "--reason", "x"],
    ["knowledge", "merge", "--id", "a", "--into", "b", "--rule", "r", "--reason", "x"],
    ["knowledge", "drop", "--id", "a", "--rule", "r", "--reason", "x"],
    ["knowledge", "retire", "--id", "a", "--rule", "r", "--reason", "x"],
    ["knowledge", "undo", "--id", "a", "--reason", "x"],
    ["sync"],
    ["listen"],
    ["status"],
    ["git"],
    ["ask", "--to", "a", "--question", "q"],
    ["reply", "--thread", "t", "--status", "answered", "--body", "b"],
    ["thread", "list"],
    ["thread", "show", "--id", "t"],
    ["thread", "close", "--id", "t"],
    ["ticket", "list"],
    ["ticket", "show", "--id", "t"],
    ["ticket", "raise-concern", "--title", "c"],
    ["task", "list"],
    ["task", "show", "--id", "t"],
    ["task", "pending-gates"],
    ["task", "board"],
    ["bus", "publish", "--to", "a", "--kind", "note", "--summary", "s"],
    ["bus", "stats"],
    ["settings", "show"],
    ["settings", "set", "k", "v"],
    ["hook", "cursor", "stop"],
    ["mcp"],
    ["doctor"],
]

_GLOBAL_FLAGS = [
    "--as",
    "backend-1",
    "--project",
    "demo",
    "--json",
    "--no-fallback",
    "-v",
    "--config",
    "config.toml",
]


def _place_globals(argv: list[str], position: str) -> list[str]:
    if position == "before":
        return [*_GLOBAL_FLAGS, *argv]
    if position == "after":
        return [argv[0], *_GLOBAL_FLAGS, *argv[1:]]
    return [*argv, *_GLOBAL_FLAGS]


def _subcommand_id(argv: list[str]) -> str:
    if len(argv) > 1 and not argv[1].startswith("-"):
        return f"{argv[0]} {argv[1]}"
    return argv[0]


@pytest.mark.parametrize("argv", _SUBCOMMANDS, ids=_subcommand_id)
@pytest.mark.parametrize("position", ["before", "after", "end"])
def test_global_flags_either_side_of_every_subcommand(argv: list[str], position: str) -> None:
    args = build_parser().parse_args(_place_globals(argv, position))
    assert args.as_agent == "backend-1"
    assert args.project == "demo"
    assert args.as_json is True
    assert args.no_fallback is True
    assert args.verbose is True
    assert args.config == Path("config.toml")


def test_later_global_flag_wins() -> None:
    args = build_parser().parse_args(["--as", "first", "sync", "--as", "backend-1"])
    assert args.as_agent == "backend-1"
    assert args.cmd == "sync"


def test_sync_help_lists_global_flags() -> None:
    parser = build_parser()
    sync = None
    for action in parser._actions:
        choices = getattr(action, "choices", None)
        if isinstance(choices, dict) and "sync" in choices:
            sync = choices["sync"]
            break
    assert sync is not None
    text = sync.format_help()
    assert "--as" in text
    assert "--project" in text
    assert "--json" in text


def test_sync_as_before_or_after_subcommand(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    repo.mkdir()
    env: dict[str, str] = {}
    rc_init = main(
        ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
        env=env,
        cwd=tmp_path,
        clock=lambda: START,
    )
    assert rc_init == 0
    capsys.readouterr()

    invocations = (
        ["--config", str(cfg), "--as", "backend-1", "sync"],
        ["--config", str(cfg), "sync", "--as", "backend-1"],
        ["sync", "--as", "backend-1", "--json", "--config", str(cfg)],
    )
    for argv in invocations:
        rc = main(argv, env=env, cwd=repo, clock=lambda: START)
        captured = capsys.readouterr()
        assert rc == 0, captured.err
        if "--json" in argv:
            body = json.loads(captured.out.strip().splitlines()[-1])
            assert body["ok"] is True
            assert body["project"]["id"] == "demo"
        else:
            assert "project: demo" in captured.out


def test_unknown_flag_after_subcommand_is_usage_error() -> None:
    assert main(["sync", "--nope"]) == 64


def test_init_yes_writes_claude_files_and_uninstall_keeps_other_servers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: home)
    from agentplane.cli.project import default_config_path

    cfg = default_config_path()
    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)
    (repo / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"other": {"command": "echo"}}}) + "\n", encoding="utf-8"
    )
    (repo / "AGENTS.md").write_text("# Notes\n\nKeep this.\n", encoding="utf-8")
    rc, body = _run_json(
        ["init", "--yes", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    assert body["result"]["client"]["applied"] == [
        ".mcp.json",
        ".claude/settings.json",
        "AGENTS.md",
    ]
    mcp = json.loads((repo / ".mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["other"]["command"] == "echo"
    http = mcp["mcpServers"]["agentplane"]
    assert http["type"] == "http"
    assert http["url"] == "http://127.0.0.1:8766/mcp/demo"
    assert http["headersHelper"] == "agentplane mcp-headers"
    assert "headers" not in http
    assert "agentplane-stdio" not in mcp["mcpServers"]
    hooks = json.loads((repo / ".claude" / "settings.json").read_text(encoding="utf-8"))
    from agentplane.runtimes.hook_events import EVENT_MAP

    for event in EVENT_MAP["claude"]:
        groups = hooks["hooks"][event]
        commands = [entry["command"] for group in groups for entry in group["hooks"]]
        assert f"agentplane hook claude {event}" in commands
    agents = (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert "Keep this." in agents
    assert "<!-- agentplane:start -->" in agents
    assert "agentplane --as <id> listen" in agents
    assert (repo / ".agentplane" / "backups").is_dir()

    rc_un, removed = _run_json(["uninstall"], env={}, cwd=repo, capsys=capsys)
    assert rc_un == 0
    assert ".mcp.json" in removed["result"]["edited"]
    restored = json.loads((repo / ".mcp.json").read_text(encoding="utf-8"))
    assert "agentplane" not in restored["mcpServers"]
    assert "agentplane-stdio" not in restored["mcpServers"]
    assert restored["mcpServers"]["other"]["command"] == "echo"
    assert "<!-- agentplane:start -->" not in (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert "Keep this." in (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert not (repo / ".claude" / "settings.json").exists()
    assert removed["result"]["autostart"]["removed"]
    from agentplane.cli.project import load_user_config

    assert load_user_config(cfg)["daemon"].get("autostart") is False


def test_init_yes_with_a_trial_config_installs_no_login_item(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)
    rc, _body = _run_json(
        ["--config", str(cfg), "init", "--yes", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    unit = tmp_path / "LaunchAgents" / "com.agentplane.daemon.plist"
    assert not unit.exists()
    rc_un, removed = _run_json(["--config", str(cfg), "uninstall"], env={}, cwd=repo, capsys=capsys)
    assert rc_un == 0
    assert removed["result"]["autostart"]["removed"] == []


def test_init_prompt_decline_names_next_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)
    rc, body = _run_json(
        ["--config", str(cfg), "init", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 1
    assert body["error"]["code"] == "not_set_up"
    assert f"agentplane init {repo} --yes --no-autostart" in body["error"]["message"]
    assert not (repo / ".mcp.json").exists()


def test_init_without_yes_on_non_tty_names_next_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)
    rc, body = _run_json(
        ["--config", str(cfg), "init", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 1
    assert body["error"]["code"] == "not_set_up"
    assert f"agentplane init {repo} --yes --no-autostart" in body["error"]["message"]
    assert not (repo / ".mcp.json").exists()


def test_init_yes_twice_does_not_duplicate_hooks_or_agents_block(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)
    argv = ["--config", str(cfg), "init", "--yes", str(repo), "--id", "demo"]
    first, _ = _run_json(argv, env={}, cwd=tmp_path, capsys=capsys)
    second, _ = _run_json(argv, env={}, cwd=repo, capsys=capsys)
    assert first == 0
    assert second == 0
    hooks = json.loads((repo / ".claude" / "settings.json").read_text(encoding="utf-8"))
    from agentplane.runtimes.hook_events import EVENT_MAP

    for event in EVENT_MAP["claude"]:
        commands = [entry["command"] for group in hooks["hooks"][event] for entry in group["hooks"]]
        assert commands.count(f"agentplane hook claude {event}") == 1
    agents = (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert agents.count("<!-- agentplane:start -->") == 1
    assert agents.count("<!-- agentplane:end -->") == 1


def test_init_refuses_invalid_json_before_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)
    (repo / ".mcp.json").write_text("{", encoding="utf-8")
    rc, body = _run_json(
        ["--config", str(cfg), "init", "--yes", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 1
    assert body["ok"] is False
    assert "not valid JSON" in body["error"]["message"]
    assert "agentplane init --yes" in body["error"]["message"]
    assert not (repo / ".claude" / "settings.json").exists()
    assert (repo / ".mcp.json").read_text(encoding="utf-8") == "{"


def test_init_skips_client_files_when_claude_is_absent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr("agentplane.runtimes.client_config.shutil.which", lambda _name: None)
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    repo.mkdir()
    rc, body = _run_json(
        ["--config", str(cfg), "init", "--yes", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    assert body["result"]["client"]["detected"] is False
    assert not (repo / ".mcp.json").exists()


def test_partial_client_write_names_uninstall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentplane.runtimes.client_config import (
        ClaudeCodeWriter,
        ClientConfigError,
        apply_planned,
    )

    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)
    planned = ClaudeCodeWriter().plan(repo, project_id="demo", port=8766)
    original = Path.write_text

    def fail_settings(self: Path, *args: Any, **kwargs: Any) -> int:
        if self.name == "settings.json":
            raise OSError("disk full")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_settings)
    with pytest.raises(ClientConfigError, match="agentplane uninstall") as raised:
        apply_planned(
            repo,
            planned,
            state_dir=repo / ".agentplane",
            project_id="demo",
            clock=lambda: START,
        )
    assert ".mcp.json" in raised.value.written
    assert (repo / ".mcp.json").is_file()


def _checks(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = body["result"]["checks"] if body.get("ok") else body["error"]["details"]["checks"]
    return {item["name"]: item for item in raw}


def _init_demo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[Path, Path]:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    repo.mkdir()
    rc, _body = _run_json(
        ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    return cfg, repo


def test_doctor_names_detach_when_daemon_and_port_are_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _init_demo(tmp_path, capsys)
    ensure_bearer_token(cfg, port=1)
    rc, body = _run_json(["--config", str(cfg), "doctor"], env={}, cwd=repo, capsys=capsys)
    checks = _checks(body)
    assert rc == 1
    assert checks["daemon"]["next"] == "agentplane serve --detach"
    assert checks["port"]["next"] == "agentplane serve --detach"


def test_doctor_names_init_when_token_or_hooks_are_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
        cfg, repo = _init_demo(tmp_path, capsys)
    kept = [
        line for line in cfg.read_text(encoding="utf-8").splitlines() if "bearer_token" not in line
    ]
    cfg.write_text("\n".join(kept) + "\n", encoding="utf-8")
    (repo / ".claude").mkdir(exist_ok=True)
    (repo / ".claude" / "settings.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    rc, body = _run_json(["--config", str(cfg), "doctor"], env={}, cwd=repo, capsys=capsys)
    checks = _checks(body)
    assert rc == 1
    assert checks["token"]["next"] == "agentplane init --yes --no-autostart"
    assert checks["hooks"]["next"] == "agentplane init --yes --no-autostart"
    assert checks["client"]["next"] == "agentplane init --yes --no-autostart"


def test_doctor_names_upgrade_and_listen(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import sqlite3

    cfg, repo = _init_demo(tmp_path, capsys)
    rc_reg, _ = _run_json(
        ["--config", str(cfg), "agent", "register", "--id", "ap-core", "--tier", "lead"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_reg == 0
    db = repo / ".agentplane" / "plane.db"
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA user_version = 0")
    conn.close()
    rc, body = _run_json(["--config", str(cfg), "doctor"], env={}, cwd=repo, capsys=capsys)
    checks = _checks(body)
    assert rc == 1
    assert checks["schema"]["next"] == "agentplane upgrade"
    assert checks["listeners"]["next"] == "agentplane listen --as ap-core"


def test_doctor_rejects_a_world_readable_token_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _init_demo(tmp_path, capsys)
    cfg.chmod(0o644)
    rc, body = _run_json(["--config", str(cfg), "doctor"], env={}, cwd=repo, capsys=capsys)
    assert rc == 1
    assert _checks(body)["token"]["next"] == "agentplane init --yes --no-autostart"


def test_doctor_names_init_when_agents_block_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: home)
    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)
    rc, _ = _run_json(
        ["init", "--yes", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    (repo / "AGENTS.md").write_text("# Notes only\n", encoding="utf-8")
    rc, body = _run_json(["doctor"], env={}, cwd=repo, capsys=capsys)
    assert rc == 1
    assert _checks(body)["client"]["next"] == "agentplane init --yes"
    assert "AGENTS.md block" in _checks(body)["client"]["detail"]


def test_doctor_names_init_without_login_item_after_a_trial_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)
    rc, _ = _run_json(
        ["--config", str(cfg), "init", "--yes", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    (repo / "AGENTS.md").write_text("# Notes only\n", encoding="utf-8")
    rc, body = _run_json(["--config", str(cfg), "doctor"], env={}, cwd=repo, capsys=capsys)
    assert rc == 1
    assert _checks(body)["client"]["next"] == "agentplane init --yes --no-autostart"
    assert "AGENTS.md block" in _checks(body)["client"]["detail"]


def test_doctor_names_autostart_when_the_unit_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentplane.cli.project import set_daemon_autostart

    cfg, repo = _init_demo(tmp_path, capsys)
    set_daemon_autostart(True, cfg)
    missing = tmp_path / "gone.plist"
    monkeypatch.setattr(
        "agentplane.cli.main.autostart_paths",
        lambda: {"launchd": missing, "systemd": tmp_path / "gone.service"},
    )
    rc, body = _run_json(["--config", str(cfg), "doctor"], env={}, cwd=repo, capsys=capsys)
    assert rc == 1
    assert _checks(body)["autostart"]["next"] == "agentplane init --autostart"


def test_join_prints_paste_prompt_without_banner(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _init_demo(tmp_path, capsys)
    rc = main(
        ["--config", str(cfg), "join", "--role", "coding", "--module", "cli"],
        env={},
        cwd=repo,
        clock=lambda: START,
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "project:" not in out
    assert "agentplane project `demo`" in out
    assert "agent `coding-1`" in out
    assert "agentplane --as coding-1 agent register --id coding-1 --role coding --module cli" in out
    assert "JSON result includes the context pack" in out
    assert "register returns the context pack" in out
    assert "lane B" not in out
    assert "agentplane --as coding-1 listen" in out
    assert "Module for this chat: `cli`" in out
    assert out.endswith("ready (module cli).\n")


def test_join_json_payload(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cfg, repo = _init_demo(tmp_path, capsys)
    rc, body = _run_json(
        ["--config", str(cfg), "join", "--role", "qa", "--id", "ap-qa"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc == 0
    result = body["result"]
    assert result["project_id"] == "demo"
    assert result["role"] == "qa"
    assert result["agent_id"] == "ap-qa"
    assert result["module"] is None
    assert "agentplane --as ap-qa listen" in result["prompt"]


def test_init_keeps_the_database_out_of_git_and_is_idempotent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    (state / "local").mkdir(parents=True)
    (state / ".gitignore").write_text("mine.txt", encoding="utf-8")
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", str(repo)], check=True)  # noqa: S603
    argv = ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"]

    rc, _ = _run_json(argv, env={}, cwd=tmp_path, capsys=capsys)
    assert rc == 0
    first = (state / ".gitignore").read_text(encoding="utf-8")
    assert first.splitlines() == [
        "mine.txt",
        "plane.db*",
        "index.db*",
        "local/",
        "backups/",
        "activity/",
        "listeners/",
        "artifacts/",
        "client.json",
        "scan.json",
        "scan.md",
        "overview.json",
        "modules.proposed.toml",
        "knowledge/.lock",
        "knowledge/candidates.jsonl",
    ]
    rc, _ = _run_json(argv, env={}, cwd=tmp_path, capsys=capsys)
    assert rc == 0
    assert (state / ".gitignore").read_text(encoding="utf-8") == first

    for name in ("plane.db-wal", "index.db", "local/secret", "knowledge.jsonl"):
        (state / name).write_text("x", encoding="utf-8")
    assert (state / "plane.db").is_file()
    listed = subprocess.run(  # noqa: S603
        [git, "-C", str(repo), "status", "--porcelain", "--untracked-files=all"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    assert ".agentplane/knowledge.jsonl" in listed
    assert not [p for p in listed if "plane.db" in p or "index.db" in p or "local/" in p]


def test_daemon_client_stays_in_the_project_of_the_current_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    first, second, stranger = (tmp_path / name / "app" for name in ("x", "y", "z"))
    for repo, title in ((first, "first task"), (second, "second task"), (stranger, "third")):
        (repo / ".agentplane").mkdir(parents=True)
        WorkflowEngine(repo / ".agentplane", clock=lambda: START).create_task(
            title, "d", for_you=FOR_YOU
        )
    add_project(first, project_id="app", config_path=cfg)
    add_project(second, project_id="app-two", config_path=cfg)
    runtime = build_daemon(port=0, config_path=cfg, interval_s=60.0, clock=lambda: START)
    ensure_bearer_token(cfg, port=runtime.port)
    runtime.server.start_background()

    def titles(repo: Path, *flags: str) -> tuple[int, Any]:
        rc, body = _run_json(
            ["--config", str(cfg), *flags, "task", "list"], env={}, cwd=repo, capsys=capsys
        )
        return rc, [row["title"] for row in body["result"]] if rc == 0 else body

    try:
        assert titles(first, "--no-fallback") == (0, ["first task"])
        assert titles(second, "--no-fallback") == (0, ["second task"])
        # Unregistered: read its own database, never the daemon's "app".
        assert titles(stranger) == (0, ["third"])
        rc, error = titles(stranger, "--no-fallback")
        assert rc == 67
        assert "agentplane project add" in error["error"]["message"]
    finally:
        runtime.stop()


def test_human_commands_use_the_database_while_the_daemon_is_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class _Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    cfg = tmp_path / "config.toml"
    repo = tmp_path / "app"
    (repo / ".agentplane").mkdir(parents=True)
    add_project(repo, project_id="app", config_path=cfg)
    base = ["--config", str(cfg)]
    assert main([*base, "agent", "register", "--id", "worker"], env={}, cwd=repo) == 0
    runtime = build_daemon(port=0, config_path=cfg, interval_s=60.0, clock=lambda: START)
    ensure_bearer_token(cfg, port=runtime.port)
    runtime.server.start_background()
    monkeypatch.setattr(sys, "stdin", _Terminal())
    capsys.readouterr()
    ask = [*base, "--as", "human", "ask", "--to", "worker", "--question", "status?"]
    try:
        assert main(ask, env={}, cwd=repo) == 0
        assert main([*ask, "--no-fallback"], env={}, cwd=repo) != 0
        assert "only a dashboard session" in capsys.readouterr().err
    finally:
        runtime.stop()


@pytest.mark.parametrize("over_http", [False, True], ids=["sqlite", "daemon"])
def test_work_commands_take_a_plan_to_an_ordered_packet(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    over_http: bool,
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    (state / "modules.toml").write_text(
        '[modules.alpha]\npaths = ["src/alpha/**"]\nrole = "coding"\nlead = "alpha-lead"\n',
        encoding="utf-8",
    )
    wf = WorkflowEngine(state, clock=lambda: START)
    task = wf.create_task("Split the goal", "One step", for_you=FOR_YOU)["task_id"]
    wf.assign_task(task, "planner", assigned_by="human")
    step = {
        "file": "src/alpha/a.py",
        "action": "modify",
        "where": "new module",
        "what": "Add the step.",
        "how": "src/agentplane/domain/workflow.py:11-26",
        "check": "uv run pytest -q",
        "standards": [],
        "depends_on": [],
    }
    second = {**step, "file": "src/alpha/b.py", "depends_on": [1]}
    submitted = wf.submit_plan(
        task,
        "planner",
        risks=plain_risks(),
        parts=plain_parts(),
        summary="Turn the goal into one work item",
        steps=[step, second],
        inputs=["docs/a.md"],
        outputs=["src/alpha/a.py", "src/alpha/b.py"],
        test_plan=["uv run pytest -q"],
        files_to_touch=["src/alpha/a.py", "src/alpha/b.py"],
    )
    assert submitted["validation"]["valid"] is True, submitted["validation"]
    gate = submitted["gate"]["gate_id"]
    wf.decide_gate(gate, decision="approved", decided_by="human")

    env = {"AGENTPLANE_PROJECT": str(repo)}
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)
    runtime = build_daemon(port=0, config_path=cfg, interval_s=60.0, clock=lambda: START)
    if over_http:
        ensure_bearer_token(cfg, port=runtime.port)
        runtime.server.start_background()
    flags = ["--no-fallback"] if over_http else []

    def run(*argv: str, actor: str = "master-1") -> tuple[int, dict[str, Any]]:
        return _run_json(
            ["--config", str(cfg), "--as", actor, *flags, *argv],
            env=env,
            cwd=repo,
            capsys=capsys,
        )

    try:
        for agent in ("master-1", "alpha-lead", "planner"):
            rc, _ = run("agent", "register", "--id", agent, "--role", "coding", "--tier", "lead")
            assert rc == 0
        with monkeypatch.context() as patch:
            patch.setattr(sys.stdin, "isatty", lambda: True)
            grant = ["--config", str(cfg), "agent", "grant", "master-1", "--tier", "master"]
            assert _run_json(grant, env=env, cwd=repo, capsys=capsys)[0] == 0
        pidfile = listener_pid_path(state, "alpha-lead")
        pidfile.parent.mkdir(parents=True)
        pidfile.write_text(f"{os.getpid()}\n", encoding="utf-8")

        rc, made = run("work", "materialize", "--task", task)
        assert rc == 0
        item = made["result"]["items"][0]["item_id"]
        rc, ready = run("work", "ready", "--module", "alpha")
        assert [row["item_id"] for row in ready["result"]["items"]] == [item]
        rc, proposed = run("work", "assign", "--item", item)
        assert proposed["result"]["proposal"]["owner"] == "alpha-lead"
        rc, ordered = run("work", "assign", "--item", item, "--owner", "alpha-lead")
        assert ordered["result"]["item"]["order_thread_id"]
        rc, built = run("work", "packet", "--item", item, "--plane-id", "sub-1")
        assert built["result"]["packet"]["files"] == ["src/alpha/a.py"]
        rc, blocked = run(
            "work", "block", "--item", item, "--reason", "anchor missing", actor="alpha-lead"
        )
        assert blocked["result"]["planner"] == "planner"

        rc, _ = run("work", "close", "--item", item, actor="alpha-lead")
        assert rc != 0
        rc, ready = run("work", "ready")
        assert [row["item_id"] for row in ready["result"]["items"]] == [item]
        report = {
            "candidates": [
                {
                    "kind": "gotcha",
                    "scopes": ["alpha"],
                    "title": "Close with a report",
                    "summary": "The report is written when the item closes.",
                    "evidence": [{"path": "src/alpha/a.py"}],
                }
            ],
            "none_reason": None,
            "used": [],
        }
        rc, closed = run(
            "work",
            "close",
            "--item",
            item,
            "--knowledge-json",
            json.dumps(report),
            actor="alpha-lead",
        )
        assert rc == 0
        assert [row["status"] for row in closed["result"]["items"]] == ["done", "ready"]
        candidates = (state / "knowledge" / "candidates.jsonl").read_text(encoding="utf-8")
        assert item in candidates
    finally:
        runtime.stop()


@pytest.mark.parametrize("value", ["{", "[1]"])
def test_work_close_rejects_a_report_that_is_not_a_json_object(
    value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["work", "close", "--item", "item_1", "--knowledge-json", value]) == 64
    assert "--knowledge-json" in capsys.readouterr().err


def test_context_section_prints_what_the_pack_omitted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    rules = "\n".join(f"rule number {n}" for n in range(200))
    (repo / "AGENTS.md").write_text(rules + "\n", encoding="utf-8")

    def context(*argv: str) -> tuple[int, dict[str, Any]]:
        full = ["--config", str(cfg), "--as", "worker-1", "context", *argv]
        return _run_json(full, env={}, cwd=repo, capsys=capsys)

    rc, packed = context("--role", "coding", "--budget", "100")
    assert "rules" in packed["result"]["omitted"]
    rc, section = context("--section", "rules", "--budget", "100")
    assert rc == 0
    assert section["result"]["text"] == f"## rules\n\n{rules}\n"
    rc, empty = context("--section", "knowledge", "--module", "cards")
    assert (rc, empty["result"]["text"]) == (0, "")
    rc, error = context("--section", "nope")
    assert rc != 0
    assert "unknown section" in error["error"]["message"]


@pytest.mark.parametrize("selector", [("--module", "cards"), ("--task", "task_cards")])
def test_the_omitted_hint_returns_the_omitted_content(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], selector: tuple[str, str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    knowledge = repo / ".agentplane" / "knowledge"
    knowledge.mkdir(parents=True)
    modules = "".join(
        f'[modules.{name}]\ntitle = "{name}"\nrole = "{role}"\nlead = "ada"\n'
        f'summary = "About {name}.{" filler" * 80}"\npaths = ["src/{name}.py"]\n'
        f'tests = ["tests/test_{name}.py"]\nscopes = ["{name}"]\n'
        for name, role in (("cards", "qa"), ("other", "coding"))
    )
    (repo / ".agentplane" / "modules.toml").write_text(modules, encoding="utf-8")
    entries = "".join(
        json.dumps(
            {
                "id": f"entry-{name}",
                "kind": "gotcha",
                "scopes": [name],
                "title": f"Title {name}",
                "summary": "filler " * 80,
                "evidence": [f"src/{name}.py:1-2"],
                "author": "ada",
                "status": "active",
                "verified_at": "2026-01-01T00:00:00Z",
            }
        )
        + "\n"
        for name in ("cards", "other")
    )
    (knowledge / "entries.jsonl").write_text(entries, encoding="utf-8")
    with write_connection(repo / ".agentplane") as conn:
        workflow_repo.insert_task(
            conn,
            task_id="task_cards",
            goal_id=None,
            title="Fix cards",
            description="d",
            role="coding",
            module="cards",
            priority=1,
            owned_paths_json="[]",
            artifacts_dir="a",
            created_by="human",
            now="2026-01-01T00:00:00Z",
        )
        workflow_repo.assign_task(
            conn,
            "task_cards",
            assignee="worker-1",
            reviewer=None,
            qa_agent=None,
            state="in_progress",
            now="2026-01-01T00:00:00Z",
        )

    def context(*argv: str) -> dict[str, Any]:
        full = ["--config", str(cfg), "--as", "worker-1", "context", *argv]
        rc, out = _run_json(full, env={}, cwd=repo, capsys=capsys)
        assert rc == 0
        return cast("dict[str, Any]", out["result"])

    packed = context(*selector, "--budget", "100")
    assert "module" in packed["omitted"]
    assert "entry-cards" not in packed["text"]
    hint = packed["text"].split("Omitted: ", 1)[1].strip()
    printed = re.findall(r"context ((?:--\w+ \S+ )?--section [a-z-]+)", hint)
    followed = {shlex.split(args)[-1]: context(*shlex.split(args))["text"] for args in printed}

    assert set(followed) == set(packed["omitted"])
    assert "About cards." in followed["module"]
    lessons = context(*selector, "--section", "knowledge")["text"]
    assert "entry-cards" in lessons
    assert "other" not in followed["module"] + lessons


def test_init_keeps_the_token_out_of_every_file_git_would_add(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)
    git = shutil.which("git")
    assert git is not None
    ignore = tmp_path / "global-ignore"
    ignore.write_text("/.mcp.json\n", encoding="utf-8")
    global_cfg = tmp_path / "global-gitconfig"
    global_cfg.write_text(f"[core]\n\texcludesfile = {ignore}\n", encoding="utf-8")
    xdg_mac = tmp_path / "xdg-mac"
    (xdg_mac / "git").mkdir(parents=True)
    (xdg_mac / "git" / "ignore").write_text("/.mcp.json\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_cfg))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_mac))
    xdg_clean = tmp_path / "xdg-clean"
    xdg_clean.mkdir()
    isolated = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "XDG_CONFIG_HOME": str(xdg_clean),
    }
    subprocess.run([git, "init", "-q", str(repo)], check=True, env=isolated)  # noqa: S603
    token = ensure_bearer_token(cfg)
    # What an earlier version wrote.
    legacy = {"type": "http", "url": "http://127.0.0.1:8766/mcp/demo"}
    legacy_headers = {"Authorization": f"Bearer {token}"}
    mcp = repo / ".mcp.json"
    mcp.write_text(
        json.dumps({"mcpServers": {"agentplane": {**legacy, "headers": legacy_headers}}}),
        encoding="utf-8",
    )
    (repo / ".agentplane").mkdir()
    _, report = _run_json(["--config", str(cfg), "doctor"], env={}, cwd=repo, capsys=capsys)
    assert "holds the daemon token" in _checks(report)["client"]["detail"]

    init = ["--config", str(cfg), "--json", "init", "--yes", str(repo), "--id", "demo"]
    assert main(init, env={}, cwd=tmp_path, clock=lambda: START) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["result"]["client"]["next"] == "agentplane serve --rotate"
    assert "agentplane serve --rotate" in out.err

    listed = subprocess.run(  # noqa: S603
        [git, "-C", str(repo), "ls-files", "--others", "--exclude-standard"],
        check=True,
        capture_output=True,
        text=True,
        env=isolated,
    ).stdout.splitlines()
    assert ".mcp.json" in listed
    assert [n for n in listed if token in (repo / n).read_text("utf-8", errors="replace")] == []
    # The backup of the old file still has it, and git does not see it.
    backups = (repo / ".agentplane" / "backups").rglob(".mcp.json")
    assert any(token in path.read_text(encoding="utf-8") for path in backups)


def test_mcp_headers_answers_only_the_local_daemon(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("agentplane.cli.main.read_daemon_pid", lambda _cfg: 1)
    cfg = tmp_path / "config.toml"
    token = ensure_bearer_token(cfg, port=8766)

    def helper(url: str | None, config: Path = cfg) -> tuple[int, str, str]:
        env = {} if url is None else {"CLAUDE_CODE_MCP_SERVER_URL": url}
        rc = main(["--config", str(config), "mcp-headers"], env=env, cwd=tmp_path)
        out = capsys.readouterr()
        return rc, out.out, out.err

    rc, out, _ = helper("http://127.0.0.1:8766/mcp/demo")
    assert (rc, json.loads(out)) == (0, {"Authorization": f"Bearer {token}"})
    for url in (
        None,
        "https://127.0.0.1:8766/mcp/demo",
        "http://127.0.0.1:9999/mcp/demo",
        "http://evil.example:8766/mcp/demo",
        "http://127.0.0.1:8766@evil.example/mcp/demo",
        "http://evil.example\\@127.0.0.1:8766/mcp/demo",
        "http://localhost:8766/mcp/demo",
    ):
        rc, out, err = helper(url)
        assert (rc, out) == (1, ""), url
        assert "no token printed" in err
    empty = tmp_path / "empty.toml"
    empty.write_text("[daemon]\nport = 8766\n", encoding="utf-8")
    rc, out, err = helper("http://127.0.0.1:8766/mcp/demo", empty)
    assert (rc, out) == (1, "")
    assert "no daemon token" in err


_OLD_STDIO = {"type": "stdio", "command": "agentplane", "args": ["mcp", "--project", "demo"]}


def _init_mcp(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], servers: dict[str, Any]
) -> tuple[Path, Path, str]:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)
    (repo / ".mcp.json").write_text(json.dumps({"mcpServers": servers}) + "\n", encoding="utf-8")
    rc = main(
        ["--config", str(cfg), "init", "--yes", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        clock=lambda: START,
    )
    out = capsys.readouterr()
    assert rc == 0, out.err
    return cfg, repo, out.out + out.err


def test_fresh_init_writes_only_the_http_mcp_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _cfg, repo, _out = _init_mcp(tmp_path, capsys, {})
    servers = json.loads((repo / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert list(servers) == ["agentplane"]
    assert servers["agentplane"]["type"] == "http"


def test_reinit_removes_the_old_stdio_entry_and_shows_it_in_the_diff(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _cfg, repo, out = _init_mcp(
        tmp_path, capsys, {"agentplane-stdio": _OLD_STDIO, "other": {"command": "echo"}}
    )
    servers = json.loads((repo / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert set(servers) == {"agentplane", "other"}
    assert "-" in out and "agentplane-stdio" in out


def test_reinit_leaves_a_user_owned_stdio_server_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mine = {"type": "stdio", "command": "node", "args": ["server.js"]}
    _cfg, repo, _out = _init_mcp(tmp_path, capsys, {"agentplane-stdio": mine})
    servers = json.loads((repo / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert servers["agentplane-stdio"] == mine
    rc = main(["--config", str(_cfg), "uninstall"], env={}, cwd=repo)
    capsys.readouterr()
    assert rc == 0
    after = json.loads((repo / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert after == {"agentplane-stdio": mine}


def test_uninstall_removes_a_leftover_stdio_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo, _out = _init_mcp(tmp_path, capsys, {"other": {"command": "echo"}})
    path = repo / ".mcp.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["mcpServers"]["agentplane-stdio"] = _OLD_STDIO
    path.write_text(json.dumps(data), encoding="utf-8")
    rc = main(["--config", str(cfg), "uninstall"], env={}, cwd=repo)
    capsys.readouterr()
    assert rc == 0
    after = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    assert after == {"other": {"command": "echo"}}


def test_old_mcp_command_fails_with_a_clear_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = main(["mcp", "--project", "demo"], env={}, cwd=tmp_path)
    out = capsys.readouterr()
    assert rc == 2
    assert out.out == ""
    assert "HTTP only" in out.err
    assert "agentplane init" in out.err
    assert "agentplane serve --detach" in out.err


def test_mcp_headers_names_detach_when_the_daemon_is_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    cfg = tmp_path / "config.toml"
    ensure_bearer_token(cfg, port=port)
    env = {"CLAUDE_CODE_MCP_SERVER_URL": f"http://127.0.0.1:{port}/mcp/demo"}
    rc = main(["--config", str(cfg), "mcp-headers"], env=env, cwd=tmp_path)
    out = capsys.readouterr()
    assert (rc, out.out) == (1, "")
    assert "agentplane serve --detach" in out.err


def test_mcp_headers_accepts_a_foreground_daemon_without_a_pidfile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import socket

    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = int(srv.getsockname()[1])
        cfg = tmp_path / "config.toml"
        token = ensure_bearer_token(cfg, port=port)
        env = {"CLAUDE_CODE_MCP_SERVER_URL": f"http://127.0.0.1:{port}/mcp/demo"}
        rc = main(["--config", str(cfg), "mcp-headers"], env=env, cwd=tmp_path)
        out = capsys.readouterr()
    assert rc == 0
    assert json.loads(out.out) == {"Authorization": f"Bearer {token}"}


def _init_with_login_item(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], cfg: Path, name: str
) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    rc, _body = _run_json(
        ["--config", str(cfg), "init", "--yes", "--autostart", str(repo), "--id", name],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    return repo


def test_uninstall_keeps_a_login_item_other_projects_need(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    first = _init_with_login_item(tmp_path, capsys, cfg, "first")
    second = _init_with_login_item(tmp_path, capsys, cfg, "second")
    unit = tmp_path / "LaunchAgents" / "com.agentplane.daemon.plist"

    rc, body = _run_json(
        ["--config", str(cfg), "uninstall", "--purge"], env={}, cwd=first, capsys=capsys
    )
    assert rc == 0
    assert body["result"]["autostart"]["kept"] is True
    assert "second" in body["result"]["autostart"]["detail"]
    assert unit.is_file()

    rc, body = _run_json(["--config", str(cfg), "uninstall"], env={}, cwd=second, capsys=capsys)
    assert rc == 0
    assert body["result"]["autostart"]["removed"] == [str(unit)]
    assert not unit.exists()


def test_uninstall_keeps_a_login_item_of_another_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init_with_login_item(tmp_path, capsys, tmp_path / "real.toml", "real")
    other = tmp_path / "scratch.toml"
    repo = tmp_path / "scratch"
    repo.mkdir()
    rc, _body = _run_json(
        ["--config", str(other), "init", "--yes", "--no-autostart", str(repo), "--id", "scratch"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    unit = tmp_path / "LaunchAgents" / "com.agentplane.daemon.plist"
    before = unit.read_text(encoding="utf-8")

    rc, body = _run_json(["--config", str(other), "uninstall"], env={}, cwd=repo, capsys=capsys)

    assert rc == 0
    assert "another config" in body["result"]["autostart"]["detail"]
    assert unit.read_text(encoding="utf-8") == before


def test_uninstall_keeps_a_login_item_it_cannot_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = _init_with_login_item(tmp_path, capsys, cfg, "demo")
    unit = tmp_path / "LaunchAgents" / "com.agentplane.daemon.plist"
    unit.write_text("not a plist", encoding="utf-8")

    rc, body = _run_json(["--config", str(cfg), "uninstall"], env={}, cwd=repo, capsys=capsys)

    assert rc == 0
    assert "cannot read" in body["result"]["autostart"]["detail"]
    assert unit.is_file()


def test_listen_ignores_non_waking_events_and_keeps_them_in_sync(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from agentplane.services import bus, roles
    from agentplane.services.talk import Talk
    from agentplane.services.tickets import TicketDesk
    from agentplane.storage.db import write_connection
    from agentplane.storage.repositories import settings

    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    repo.mkdir()
    rc, _ = _run_json(
        ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    sdir = repo / ".agentplane"

    with write_connection(sdir) as conn:
        settings.set_setting(conn, "qa_agent", "ap-qa", now="2026-01-01T00:00:00Z")
        for aid, role, tier in [
            ("ap-master", "master", "master"),
            ("ap-qa", "qa", "lead"),
            ("core-1", "worker", "worker"),
        ]:
            roles.register_agent(
                conn,
                agent_id=aid,
                role=role,
                tier=tier,
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                owned_paths=[],
                status="idle",
                metadata={},
                human_via=False,
                now="2026-01-01T00:00:00Z",
            )
        # Publish >20 non-waking events (broadcasts and closed/extended notices)
        for i in range(25):
            bus.publish(
                conn,
                channel="gate" if i % 2 == 0 else "review",
                from_agent="ap-master",
                to_agent="all",
                kind="task.done" if i % 2 == 0 else "task.ready_for_review",
                summary=f"broadcast {i}",
                now="2026-01-01T00:00:01Z",
            )
        bus.publish(
            conn,
            channel="chat",
            from_agent="ap-master",
            to_agent="core-1",
            kind="order.closed",
            summary="order closed",
            now="2026-01-01T00:00:02Z",
        )
        bus.publish(
            conn,
            channel="ask",
            from_agent="ap-master",
            to_agent="core-1",
            kind="ask.extended",
            summary="ask extended",
            now="2026-01-01T00:00:03Z",
        )

    # 1) listen times out (rc=2) instead of waking for broadcasts/closed/extended
    rc, msg = run_listener(sdir, "core-1", timeout_s=0.05, poll_s=0.01, clock=lambda: START)
    assert rc == 2
    assert "timeout" in msg

    # 2) sync --json still shows all 27 unread events
    rc_sync, sync_body = _run_json(
        ["--config", str(cfg), "--as", "core-1", "sync"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_sync == 0
    assert sync_body["result"]["unread_count"] == 27

    # 3) A waking event after >20 non-waking events still wakes listen (not starved by limit=20)
    with write_connection(sdir) as conn:
        bus.publish(
            conn,
            channel="ask",
            from_agent="ap-master",
            to_agent="core-1",
            kind="ask.new",
            summary="[ask_1] please check",
            now="2026-01-01T00:00:04Z",
        )
    rc, msg = run_listener(sdir, "core-1", timeout_s=0.1, poll_s=0.01, clock=lambda: START)
    assert rc == 0
    assert "1 new" in msg
    assert "ask.new" in msg

    # 4) Answered-unclosed threads in inbox do not cause '0 new' immediate exit
    from agentplane.services.knowledge import KnowledgeStore

    ks = KnowledgeStore(repo, sdir)
    talk = Talk(sdir, knowledge=ks)
    tid = talk.ask("ap-qa", "core-1", "ready?")["thread_id"]
    talk.reply(tid, "core-1", status="answered", body="yes")
    rc_qa_sync, _ = _run_json(
        ["--config", str(cfg), "--as", "ap-qa", "sync", "--advance", "--limit", "50"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_qa_sync == 0
    rc_qa, msg_qa = run_listener(sdir, "ap-qa", timeout_s=0.05, poll_s=0.01, clock=lambda: START)
    assert rc_qa == 2, msg_qa

    # 5) QA's open decide (concern) and verify (fixed ticket) items wake listen
    desk = TicketDesk(sdir, knowledge=ks)
    concern_id = desk.raise_concern("core-1", "open concern")["concern_id"]
    rc_qa_sync2, _ = _run_json(
        ["--config", str(cfg), "--as", "ap-qa", "sync", "--advance", "--limit", "50"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_qa_sync2 == 0
    rc_qa_decide, msg_qa_decide = run_listener(
        sdir, "ap-qa", timeout_s=0.05, poll_s=0.01, clock=lambda: START
    )
    assert rc_qa_decide == 0
    assert "1 in inbox" in msg_qa_decide
    assert concern_id in msg_qa_decide
    rc_qa_sync_quiet, _ = _run_json(
        ["--config", str(cfg), "--as", "ap-qa", "sync", "--advance", "--limit", "50"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_qa_sync_quiet == 0
    rc_qa_quiet, msg_qa_quiet = run_listener(
        sdir, "ap-qa", timeout_s=0.05, poll_s=0.01, clock=lambda: START
    )
    assert rc_qa_quiet == 2, msg_qa_quiet
    rc_qa_sync_still, body_qa_sync_still = _run_json(
        ["--config", str(cfg), "--as", "ap-qa", "sync", "--limit", "50"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_qa_sync_still == 0
    assert any(item["id"] == concern_id for item in body_qa_sync_still["result"]["inbox"])

    tk = desk.report("ap-qa", "bug", "body", severity="major", evidence=["src/x.py"])["ticket_id"]
    desk.triage(tk, "ap-master", root_cause="rc", acceptance="acc")
    desk.assign(tk, "ap-master", owner="core-1")
    desk.start(tk, "core-1", eta_minutes=30)
    desk.mark_fixed(
        tk,
        "core-1",
        note="fixed",
        knowledge={"candidates": [], "none_reason": "test", "used": []},
    )
    rc_qa_sync3, _ = _run_json(
        ["--config", str(cfg), "--as", "ap-qa", "sync", "--advance", "--limit", "50"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_qa_sync3 == 0
    rc_qa_verify, msg_qa_verify = run_listener(
        sdir, "ap-qa", timeout_s=0.05, poll_s=0.01, clock=lambda: START
    )
    assert rc_qa_verify == 0
    assert "1 in inbox" in msg_qa_verify
    assert tk in msg_qa_verify
    rc_qa_sync_both, body_qa_sync_both = _run_json(
        ["--config", str(cfg), "--as", "ap-qa", "sync", "--limit", "50"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_qa_sync_both == 0
    listed = {item["id"] for item in body_qa_sync_both["result"]["inbox"]}
    assert concern_id in listed
    assert tk in listed

    # 6) plan.validation_failed wakes its planner
    with write_connection(sdir) as conn:
        bus.publish(
            conn,
            channel="plan",
            from_agent="agent_plane",
            to_agent="core-1",
            kind="plan.validation_failed",
            summary="plan failed validation",
            now="2026-01-01T00:00:05Z",
        )
    rc_plan, msg_plan = run_listener(
        sdir, "core-1", timeout_s=0.05, poll_s=0.01, clock=lambda: START
    )
    assert rc_plan == 0
    assert "plan.validation_failed" in msg_plan

    # 7) Stop/change events wake the assignee (cancel, block, reassign, rejected, changes_requested)
    from agentplane.services.workflow import WorkflowEngine

    wf = WorkflowEngine(sdir, knowledge=ks)
    t_cancel = wf.create_task("t1", "d1", created_by="ap-master", for_you=FOR_YOU)["task_id"]
    wf.assign_task(t_cancel, "core-1", assigned_by="ap-master")
    rc_s, _ = _run_json(
        ["--config", str(cfg), "--as", "core-1", "sync", "--advance", "--limit", "50"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_s == 0
    wf.cancel_task(t_cancel, "stop", actor="ap-master")
    rc_c, msg_c = run_listener(sdir, "core-1", timeout_s=0.05, poll_s=0.01, clock=lambda: START)
    assert rc_c == 0
    assert "task.cancelled" in msg_c

    t_block = wf.create_task("t2", "d2", created_by="ap-master", for_you=FOR_YOU)["task_id"]
    wf.assign_task(t_block, "core-1", assigned_by="ap-master")
    rc_s2, _ = _run_json(
        ["--config", str(cfg), "--as", "core-1", "sync", "--advance", "--limit", "50"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_s2 == 0
    _run_json(
        ["--config", str(cfg), "--as", "ap-master", "sync", "--advance", "--limit", "50"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    wf.block_task(t_block, "waiting", actor="ap-master")
    rc_b, msg_b = run_listener(sdir, "core-1", timeout_s=0.05, poll_s=0.01, clock=lambda: START)
    assert rc_b == 0
    assert "task.blocked" in msg_b
    # Unrelated agent does not wake on task.blocked
    rc_other, _ = run_listener(sdir, "ap-master", timeout_s=0.05, poll_s=0.01, clock=lambda: START)
    assert rc_other == 2

    rc_s3, _ = _run_json(
        ["--config", str(cfg), "--as", "core-1", "sync", "--advance", "--limit", "50"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_s3 == 0
    for kind, ch in (
        ("task.reassigned", "task"),
        ("gate.rejected", "gate"),
        ("gate.changes_requested", "gate"),
    ):
        with write_connection(sdir) as conn:
            bus.publish(
                conn,
                channel=ch,
                from_agent="ap-master",
                to_agent="core-1",
                kind=kind,
                summary=f"{kind} notice",
                now="2026-01-01T00:00:06Z",
            )
        rc_k, msg_k = run_listener(sdir, "core-1", timeout_s=0.05, poll_s=0.01, clock=lambda: START)
        assert rc_k == 0
        assert kind in msg_k
        _run_json(
            ["--config", str(cfg), "--as", "core-1", "sync", "--advance", "--limit", "50"],
            env={},
            cwd=repo,
            capsys=capsys,
        )


def test_bus_publish_wake_broadcast_permissions_and_delivery(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from agentplane.services import roles
    from agentplane.storage.db import write_connection

    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    repo.mkdir()
    rc, _ = _run_json(
        ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    sdir = repo / ".agentplane"
    with write_connection(sdir) as conn:
        for aid, role, tier in [
            ("ap-master", "master", "master"),
            ("worker-1", "worker", "worker"),
            ("worker-2", "worker", "worker"),
        ]:
            roles.register_agent(
                conn,
                agent_id=aid,
                role=role,
                tier=tier,
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                owned_paths=[],
                status="idle",
                metadata={},
                human_via=False,
                now="2026-01-01T00:00:00Z",
            )

    # Worker cannot publish --to all --wake
    rc_w, err_w = _run_json(
        [
            "--config",
            str(cfg),
            "--as",
            "worker-1",
            "bus",
            "publish",
            "--to",
            "all",
            "--kind",
            "chat.note",
            "--summary",
            "wake everyone",
            "--wake",
        ],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_w != 0
    assert "human or a master" in err_w["error"]["message"]

    # Master can publish --to all --wake and it wakes worker-2
    rc_m, _ = _run_json(
        [
            "--config",
            str(cfg),
            "--as",
            "ap-master",
            "bus",
            "publish",
            "--to",
            "all",
            "--kind",
            "chat.note",
            "--summary",
            "freeze starts now",
            "--wake",
        ],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_m == 0
    rc_l, msg_l = run_listener(sdir, "worker-2", timeout_s=0.1, poll_s=0.01, clock=lambda: START)
    assert rc_l == 0
    assert "freeze starts now" in msg_l


@pytest.mark.parametrize("bad_id", ["bad\nid", "bad[id]", "bad id"])
def test_cli_agent_register_refuses_invalid_agent_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], bad_id: str
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    repo.mkdir()
    rc, _ = _run_json(
        ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    rc_reg, err = _run_json(
        ["--config", str(cfg), "agent", "register", "--id", bad_id, "--role", "worker"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_reg != 0
    assert "invalid agent id" in err["error"]["message"]


def test_cli_register_and_join_allow_legacy_agent_id_already_on_board(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from agentplane.storage.db import write_connection
    from agentplane.storage.repositories.agents import upsert_agent

    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    repo.mkdir()
    rc, _ = _run_json(
        ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    with write_connection(repo / ".agentplane") as conn:
        upsert_agent(
            conn,
            agent_id="Legacy.Agent",
            role="worker",
            tier="worker",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now="2026-01-01T00:00:00Z",
        )
    rc_reg, reg_body = _run_json(
        ["--config", str(cfg), "agent", "register", "--id", "Legacy.Agent", "--role", "worker"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_reg == 0
    assert reg_body["result"]["agent_id"] == "Legacy.Agent"

    rc_join, join_body = _run_json(
        ["--config", str(cfg), "join", "--role", "worker", "--id", "Legacy.Agent"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    assert rc_join == 0
    assert join_body["result"]["agent_id"] == "Legacy.Agent"


def test_next_step_names_who_clears_gate2_blockers_instead_of_offering_gate2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentplane.services.knowledge import KnowledgeStore
    from agentplane.services.pulls import PullService
    from agentplane.services.workflow import WorkflowEngine

    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    repo.mkdir()
    rc, _ = _run_json(
        ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    sdir = repo / ".agentplane"
    for agent_id, role in [("worker-1", "worker"), ("ap-master", "master"), ("qa-2", "qa")]:
        rc_reg, _ = _run_json(
            ["--config", str(cfg), "agent", "register", "--id", agent_id, "--role", role],
            env={},
            cwd=repo,
            capsys=capsys,
        )
        assert rc_reg == 0
    wf = WorkflowEngine(sdir, knowledge=KnowledgeStore(repo, sdir))
    pulls = PullService(sdir)

    tid = wf.create_task("Gate 2 blockers", "Test next_step", for_you=FOR_YOU)["task_id"]
    wf.assign_task(tid, "worker-1", reviewer="ap-master", qa_agent="qa-2", assigned_by="human")
    plan = wf.submit_plan(
        tid,
        risks=plain_risks(),
        parts=plain_parts(),
        author="worker-1",
        summary="Plan for testing Gate 2 blockers",
        steps=["step 1"],
        inputs=["a.py"],
        outputs=["b.py"],
        test_plan=["pytest"],
        files_to_touch=["b.py"],
    )
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved", decided_by="human")
    wf.submit_work(
        tid,
        author="worker-1",
        summary="done",
        changed_files=["b.py"],
        test_summary="pytest",
        knowledge={"candidates": [], "none_reason": "none", "used": []},
    )
    pulls.link(tid, 99, by="worker-1", head_sha="deadbeef", state="draft")
    wf.submit_review(tid, "ap-master", kind="code_review", verdict="pass", summary="ok")

    monkeypatch.chdir(repo)
    capsys.readouterr()
    rc_qa = main(
        [
            "--config",
            str(cfg),
            "--as",
            "qa-2",
            "task",
            "submit-qa",
            "--id",
            tid,
            "--verdict",
            "pass",
            "--head",
            "deadbeef",
            "--summary",
            "ok",
        ]
    )
    assert rc_qa == 0
    next_lines = capsys.readouterr().out
    assert "approve Gate 2" not in next_lines
    assert "worker-1" in next_lines
    assert "task link-pr" in next_lines
    assert "--state ready" in next_lines

    # Clear draft -> Gate 2 opens; then move head -> Gate 2 withheld and qa-2 named
    pulls.link(tid, 99, by="worker-1", state="ready")
    pulls.link(tid, 99, by="worker-1", head_sha="cafebabe")
    rc_sync2 = main(["--config", str(cfg), "--as", "qa-2", "sync"])
    assert rc_sync2 == 0
    next_lines2 = capsys.readouterr().out
    assert "approve Gate 2" not in next_lines2
    assert "qa-2" in next_lines2
    assert "task pr-verdict" in next_lines2
    assert "cafebabe" in next_lines2


class _SlowModel(StubEmbeddingProvider):
    """A local model as far as the pause check goes, without a model."""

    name = "ollama"


def _indexed_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "my app"
    repo.mkdir()
    for number in range(20):
        (repo / f"mod{number}.py").write_text(f"def walrus{number}() -> None: ...\n")
    for command in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", "-C", str(repo), *command], check=True)  # noqa: S603, S607
    monkeypatch.setattr("agentplane.cli.main.get_provider", lambda _name, **_: _SlowModel())
    return repo


def test_a_paused_index_says_why_and_the_printed_command_finishes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _indexed_repo(tmp_path, monkeypatch)
    low = [True]
    monkeypatch.setattr("agentplane.cli.main.memory_pressure", lambda: low[0])
    config = tmp_path / "my config" / "config.toml"
    argv = ["--config", str(config), "--json", "index", str(repo), "--provider", "ollama"]

    assert main([*argv, "--force"], env={}, cwd=tmp_path) == 0

    captured = capsys.readouterr()
    result = json.loads(captured.out)["result"]
    assert "reading the files to index" in captured.err
    assert result["pending"] == result["chunks_total"] == 20
    note = result["note"]
    assert "the computer is low on memory: 20 passages were not embedded" in note
    assert "Keyword search works now." in note
    command = shlex.split(note.partition("run this: ")[2])
    assert command == [
        *("agentplane", "--config", str(config.resolve()), "index", str(repo.resolve())),
        *("--provider", "ollama", "--force"),
    ]

    low[0] = False
    assert main(["--json", *command[1:]], env={}, cwd=tmp_path) == 0
    finished = json.loads(capsys.readouterr().out)["result"]
    assert finished["pending"] == 0
    assert finished["embedded"] == 20
    assert "note" not in finished


def test_the_pause_command_keeps_the_address_and_never_prints_the_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _indexed_repo(tmp_path, monkeypatch)
    monkeypatch.setattr("agentplane.cli.main.memory_pressure", lambda: True)
    argv = [
        *("index", str(repo), "--provider", "openai-compatible", "--no-allow-remote"),
        *("--openai-base-url", "http://127.0.0.1:9/v1", "--openai-api-key", "sekret"),
    ]

    assert main(argv, env={}, cwd=tmp_path) == 0

    out = capsys.readouterr().out
    assert "with your --openai-api-key added: agentplane index " in out
    assert "--openai-base-url http://127.0.0.1:9/v1 --no-allow-remote" in out
    assert "sekret" not in out


def test_a_long_index_run_says_how_far_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _indexed_repo(tmp_path, monkeypatch)
    monkeypatch.setattr("agentplane.cli.main.memory_pressure", lambda: False)
    ticks = iter(range(0, 1000, 3))
    monkeypatch.setattr("agentplane.cli.init_offers.time.monotonic", lambda: next(ticks))

    assert main(["index", str(repo), "--provider", "ollama"], env={}, cwd=tmp_path) == 0

    said = capsys.readouterr().err.splitlines()
    assert said[-2:] == ["indexed 16 of 20 passages...", "indexed 20 of 20 passages..."]


def test_doctor_counts_old_and_finished_agents_without_calling_them_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _init_demo(tmp_path, capsys)
    for name in ("long-gone", "old-with-work", "finished-one", "recent"):
        _run_json(
            ["--config", str(cfg), "agent", "register", "--id", name, "--tier", "worker"],
            env={},
            cwd=repo,
            capsys=capsys,
        )
    eight_days = (START - timedelta(days=8)).isoformat()
    state = repo / ".agentplane"
    with write_connection(state) as conn:
        conn.execute(
            "UPDATE agents SET last_seen = ? WHERE agent_id IN ('long-gone', 'old-with-work')",
            (eight_days,),
        )
        conn.execute("UPDATE agents SET status = 'finished' WHERE agent_id = 'finished-one'")
    engine = WorkflowEngine(state)
    task = engine.create_task("Held", "Held", for_you=FOR_YOU)
    engine.assign_task(task["task_id"], "old-with-work", assigned_by="human")

    _, body = _run_json(["--config", str(cfg), "doctor"], env={}, cwd=repo, capsys=capsys)

    listeners = _checks(body)["listeners"]
    assert not listeners["ok"]
    assert listeners["detail"].startswith("listeners down: ")
    assert "old-with-work" in listeners["detail"]
    assert "recent" in listeners["detail"]
    assert "long-gone" not in listeners["detail"]
    assert "finished-one" not in listeners["detail"]
    assert "(2 old or finished agents left out)" in listeners["detail"]


def test_doctor_passes_a_board_that_only_has_old_agents(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _init_demo(tmp_path, capsys)
    _run_json(
        ["--config", str(cfg), "agent", "register", "--id", "long-gone", "--tier", "worker"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    with write_connection(repo / ".agentplane") as conn:
        conn.execute(
            "UPDATE agents SET last_seen = ?",
            ((START - timedelta(days=8)).isoformat(),),
        )

    _, body = _run_json(["--config", str(cfg), "doctor"], env={}, cwd=repo, capsys=capsys)

    listeners = _checks(body)["listeners"]
    assert listeners["ok"]
    assert listeners["detail"] == "no agent needs a listener (1 old or finished agent left out)"


def test_doctor_counts_every_agent_when_an_older_database_cannot_say_which_are_old(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo = _init_demo(tmp_path, capsys)
    _run_json(
        ["--config", str(cfg), "agent", "register", "--id", "long-gone", "--tier", "worker"],
        env={},
        cwd=repo,
        capsys=capsys,
    )
    conn = sqlite3.connect(repo / ".agentplane" / "plane.db")
    conn.execute("DROP TABLE presence")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()

    _, body = _run_json(["--config", str(cfg), "doctor"], env={}, cwd=repo, capsys=capsys)

    listeners = _checks(body)["listeners"]
    assert listeners["next"] == "agentplane listen --as long-gone"
    assert "left out" not in listeners["detail"]
