"""Tests for the unified ``agentplane`` CLI, listener pidfile adapter, and runtime hooks."""

from __future__ import annotations

import io
import json
import os
import sys
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.listen import FileListenerHealth, listener_pid_path, run_listener
from agentplane.cli.main import build_parser, main
from agentplane.cli.project import ensure_bearer_token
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

    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    repo.mkdir()
    rc, _init = _run_json(
        ["--config", str(cfg), "init", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        capsys=capsys,
    )
    assert rc == 0
    rc_up, upgraded = _run_json(["--config", str(cfg), "upgrade"], env={}, cwd=repo, capsys=capsys)
    assert rc_up == 0
    assert upgraded["result"]["schema_version"] == 1

    rc_self, self_test = _run_json(["self-test"], env={}, cwd=tmp_path, capsys=capsys)
    assert rc_self == 0
    assert self_test["result"]["ok"] is True

    mcp = repo / ".cursor" / "mcp.json"
    mcp.parent.mkdir(parents=True)
    mcp.write_text('{"mcpServers": {"agentplane": {}}}\n', encoding="utf-8")
    unrelated = repo / ".claude" / "settings.json"
    unrelated.parent.mkdir(parents=True)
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


def test_no_fallback_exits_67_when_daemon_is_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    repo.mkdir()
    assert (
        _run_json(
            ["--config", str(cfg), "init", str(repo), "--id", "demo"],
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


def test_http_first_client_uses_daemon_when_it_is_up(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _StubDaemon)
    httpd.posts = []  # type: ignore[attr-defined]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = tmp_path / "config.toml"
        repo = tmp_path / "demo"
        repo.mkdir()
        assert (
            _run_json(
                ["--config", str(cfg), "init", str(repo), "--id", "demo"],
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
    ["project", "list"],
    ["project", "add", "repo"],
    ["project", "remove", "demo"],
    ["whoami"],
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
    ["sync"],
    ["listen"],
    ["status"],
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
        ["--config", str(cfg), "init", str(repo), "--id", "demo"],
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
