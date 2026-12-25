"""Tests for cli/compose.py and cli/serve.py."""

from __future__ import annotations

import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

from agentplane.cli.compose import build_daemon
from agentplane.cli.listen import listener_pid_path
from agentplane.cli.main import main
from agentplane.cli.project import (
    add_project,
    ensure_bearer_token,
    knowledge_store,
    read_bearer_token,
)
from agentplane.cli.serve import (
    _daemon_child_env,
    build_parser,
    port_open,
    read_daemon_pid,
    start_detached,
)
from agentplane.services.clock import utc_now
from agentplane.services.tickets import TicketDesk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import settings as settings_repo


def test_build_daemon_starts_stops_and_rotates_token(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    rt = build_daemon(port=0, config_path=cfg, interval_s=60.0)
    assert rt.pair_url.startswith(f"http://127.0.0.1:{rt.port}/pair#")
    tok1 = read_bearer_token(cfg)
    assert tok1 is not None

    rt.start_background()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", rt.port, timeout=5)
        conn.request("GET", "/v1/health", headers={"Authorization": f"Bearer {tok1}"})
        resp = conn.getresponse()
        assert resp.status == 200
        data = json.loads(resp.read().decode("utf-8"))
        assert data["status"] == "ok"
        conn.close()
    finally:
        rt.stop()

    rt2 = build_daemon(port=0, rotate=True, config_path=cfg, interval_s=60.0)
    tok2 = read_bearer_token(cfg)
    assert tok2 is not None and tok2 != tok1
    rt2.stop()


def test_daemon_reads_each_projects_listener_pidfiles(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    for name, listening in (("one", True), ("two", False)):
        state = tmp_path / name / ".agentplane"
        state.mkdir(parents=True)
        with write_connection(state) as conn:
            agents_repo.upsert_agent(
                conn,
                agent_id="backend-1",
                role="coding",
                tier="worker",
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=utc_now().isoformat(),
            )
        add_project(tmp_path / name, project_id=name, name=name, config_path=cfg)
        if listening:
            pidfile = listener_pid_path(state, "backend-1")
            pidfile.parent.mkdir(parents=True)
            pidfile.write_text(f"{os.getpid()}\n", encoding="utf-8")

    rt = build_daemon(port=0, config_path=cfg, interval_s=60.0)
    token = read_bearer_token(cfg)
    rt.server.start_background()
    try:
        seen = {}
        for name in ("one", "two"):
            conn = http.client.HTTPConnection("127.0.0.1", rt.port, timeout=5)
            conn.request(
                "GET",
                f"/v1/projects/{name}/health",
                headers={"Authorization": f"Bearer {token}"},
            )
            health = json.loads(conn.getresponse().read())["health"]
            seen[name] = health["agents"][0]["listener"]
            conn.close()
    finally:
        rt.stop()
    assert seen == {"one": "up", "two": "down"}

    ticked = rt.scheduler.tick_once()["projects"]
    assert "error" not in ticked["one"]


def test_serve_parser_defaults() -> None:
    args = build_parser().parse_args([])
    assert args.port is None
    assert args.rotate is False
    assert args.interval == 10.0
    assert args.config is None
    assert args.detach is False


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _stop(pid: int | None) -> None:
    if not pid:
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return


def test_detach_starts_once_and_refuses_a_busy_port(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    port = _free_port()
    first = start_detached(port=port, config_path=cfg, interval_s=60.0, wait_s=60.0)
    try:
        assert first["ok"] is True, first
        assert (tmp_path / "daemon.log").is_file()
        assert (tmp_path / "daemon.pid").is_file()
        second = start_detached(port=port, config_path=cfg, interval_s=60.0, wait_s=2.0)
        assert second["already"] is True
        assert second["pid"] == first["pid"]
        # The running daemon's address is named, and no login link is handed out.
        assert f"http://127.0.0.1:{port}/" in second["detail"]
        assert "pair#" not in second["detail"]
    finally:
        _stop(first.get("pid"))

    other = tmp_path / "other" / "config.toml"
    other.parent.mkdir()
    held = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    held.bind(("127.0.0.1", 0))
    busy = int(held.getsockname()[1])
    held.listen(1)
    try:
        blocked = start_detached(port=busy, config_path=other, interval_s=60.0, wait_s=1.0)
        assert blocked["ok"] is False
        assert blocked["next"] == "agentplane serve --detach"
        assert "agentplane serve --detach" in blocked["detail"]
    finally:
        held.close()


def test_a_deleted_log_does_not_stall_a_start_that_is_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # daemon.log is removed while the daemon starts: the port opens, the banner can never
    # be read, and the start must report success after the short wait, not the full one.
    from agentplane.cli import serve

    real_spawn = serve._spawn_detached

    def spawn_then_delete_log(
        cmd: list[str], log_path: Path, env: dict[str, str], **kwargs: Any
    ) -> Any:
        spawned = real_spawn(cmd, log_path, env, **kwargs)
        log_path.unlink(missing_ok=True)
        return spawned

    monkeypatch.setattr(serve, "_spawn_detached", spawn_then_delete_log)
    started_at = time.monotonic()
    started = start_detached(
        port=_free_port(),
        config_path=tmp_path / "cfg" / "config.toml",
        interval_s=60.0,
        wait_s=60.0,
    )
    try:
        assert started["ok"] is True, started
        assert time.monotonic() - started_at < 30
    finally:
        _stop(started.get("pid"))


def test_one_failed_log_read_does_not_end_the_wait_for_the_banner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # tkt_c84f538f63: a read of daemon.log that fails once, while the banner is still on its
    # way, must not end the wait. The start returns only when the log stays unreadable.
    from agentplane.cli import serve

    monkeypatch.setattr(serve, "_log_ready", lambda path, offset: False)
    monkeypatch.setattr(serve, "_PORT_GRACE_S", 2.0)
    reads = {"n": 0}

    def fails_every_other_read(path: Path) -> bool:
        reads["n"] += 1
        return reads["n"] % 2 == 0

    monkeypatch.setattr(serve, "_log_readable", fails_every_other_read)
    started = start_detached(
        port=_free_port(),
        config_path=tmp_path / "cfg" / "config.toml",
        interval_s=60.0,
        wait_s=2.0,
    )

    assert started["ok"] is False, started


def test_detached_daemon_does_not_import_from_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    package = repo / "agentplane" / "cli"
    package.mkdir(parents=True)
    (repo / "agentplane" / "__init__.py").write_text("", encoding="utf-8")
    (package / "__init__.py").write_text("", encoding="utf-8")
    marker = tmp_path / "imported-from-cwd"
    (package / "serve.py").write_text(f"open({str(marker)!r}, 'w').close()\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(repo)

    started = start_detached(
        port=_free_port(),
        config_path=tmp_path / "cfg" / "config.toml",
        interval_s=60.0,
        wait_s=60.0,
    )
    try:
        assert not marker.exists()
        assert started["ok"] is True, started
    finally:
        _stop(started.get("pid"))


def test_init_doctor_reports_a_live_daemon(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "agentplane.runtimes.client_config.ClaudeCodeWriter.detect",
        lambda _self, _repo, **_kwargs: False,
    )
    cfg = tmp_path / "config.toml"
    port = _free_port()
    ensure_bearer_token(cfg, port=port)
    repo = tmp_path / "demo"
    repo.mkdir()
    rc = main(
        ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
    )
    pid = read_daemon_pid(cfg)
    try:
        assert rc == 0
        assert pid is not None
        capsys.readouterr()
        rc_doc = main(["--json", "--config", str(cfg), "doctor"], env={}, cwd=repo)
        captured = capsys.readouterr()
        body = json.loads(captured.out.strip().splitlines()[-1])
        assert rc_doc == 0, captured.err
        assert body["result"]["ok"] is True
    finally:
        _stop(pid)


def test_mcp_over_http_with_the_mcp_headers_token(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real temporary daemon: tools/list and tools/call with the header mcp-headers prints."""
    monkeypatch.setattr(
        "agentplane.runtimes.client_config.ClaudeCodeWriter.detect",
        lambda _self, _repo, **_kwargs: False,
    )
    cfg = tmp_path / "config.toml"
    port = _free_port()
    ensure_bearer_token(cfg, port=port)
    repo = tmp_path / "demo"
    repo.mkdir()
    rc = main(
        ["--config", str(cfg), "init", "--yes", "--no-autostart", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
    )
    pid = read_daemon_pid(cfg)
    try:
        assert rc == 0
        assert pid is not None
        capsys.readouterr()
        with write_connection(repo / ".agentplane") as conn:
            agents_repo.upsert_agent(
                conn,
                agent_id="tester",
                role="coding",
                tier="lead",
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=utc_now().isoformat(),
            )
        url = f"http://127.0.0.1:{port}/mcp/demo"
        rc_h = main(
            ["--config", str(cfg), "mcp-headers"],
            env={"CLAUDE_CODE_MCP_SERVER_URL": url},
            cwd=repo,
        )
        header = json.loads(capsys.readouterr().out)
        assert rc_h == 0

        def call(body: dict[str, object]) -> dict[str, object]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request(
                    "POST",
                    "/mcp/demo",
                    body=json.dumps(body).encode("utf-8"),
                    headers={
                        **header,
                        "Content-Type": "application/json",
                        "X-AgentPlane-Agent": "tester",
                    },
                )
                resp = conn.getresponse()
                assert resp.status == 200
                return dict(json.loads(resp.read().decode("utf-8")))
            finally:
                conn.close()

        listed = call({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in listed["result"]["tools"]}  # type: ignore[index,union-attr]
        assert "plane_health" in names
        called = call(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "plane_health"},
            }
        )
        text = called["result"]["content"][0]["text"]  # type: ignore[index]
        assert json.loads(text)["project"]["id"] == "demo"
    finally:
        _stop(pid)


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT], ids=["sigterm", "sigint"])
def test_signal_stops_the_foreground_daemon(tmp_path: Path, signum: int) -> None:
    port = _free_port()
    argv = ["-P", "-m", "agentplane.cli.serve", "--port", str(port), "--config"]
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, *argv, str(tmp_path / "config.toml")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=_daemon_child_env(),
    )
    try:
        deadline = time.monotonic() + 30.0
        while not port_open(port) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert port_open(port)
        proc.send_signal(signum)
        assert proc.wait(timeout=15.0) == 0
        assert not port_open(port)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)


def test_detach_spawn_works_when_the_log_lands_on_fd_3(tmp_path: Path) -> None:
    log = tmp_path / "daemon.log"
    script = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from agentplane.cli.serve import _spawn_detached\n"
        "os.closerange(3, 256)\n"
        "child = [sys.executable, '-c', 'print(\"from the child\")']\n"
        f"pid = _spawn_detached(child, Path({str(log)!r}), dict(os.environ))\n"
        "sys.exit(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]))\n"
    )
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert done.returncode == 0, done.stderr
    assert "from the child" in log.read_text(encoding="utf-8")


_REPORT = {
    "candidates": [
        {
            "kind": "gotcha",
            "scopes": ["api"],
            "title": "The daemon keeps reports",
            "summary": "A report sent over REST reaches the knowledge directory.",
            "evidence": [{"path": "src/a.py"}],
        }
    ],
    "none_reason": None,
    "used": [{"id": "gotcha-v1", "verdict": "wrong"}],
}


@pytest.mark.parametrize("close", ["ticket-fixed", "submit-work"])
def test_daemon_keeps_closing_knowledge_reports(tmp_path: Path, close: str) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    now = utc_now().isoformat()
    with write_connection(state) as conn:
        for agent_id in ("master", "worker", "ap-qa"):
            agents_repo.upsert_agent(
                conn,
                agent_id=agent_id,
                role="coding",
                tier="master" if agent_id == "master" else "lead",
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=now,
            )
        settings_repo.set_setting(conn, "qa_agent", "ap-qa", now=now)
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)
    store = knowledge_store(repo, state)
    store.append_entry(
        {
            "id": "gotcha-v1",
            "kind": "gotcha",
            "scopes": ["api"],
            "title": "An entry that turns out wrong",
            "summary": "Used by the worker, then reported wrong.",
            "evidence": [{"path": "src/a.py", "line_hash": "0" * 64}],
            "author": "worker",
            "verified_at": now,
            "status": "active",
        }
    )
    if close == "ticket-fixed":
        desk = TicketDesk(state, knowledge=store)
        ticket = desk.report("ap-qa", "broken", "steps", severity="major", evidence=["log:1"])
        item = str(ticket["ticket_id"])
        desk.triage(item, "master", owner="worker", root_cause="missing", acceptance="passes")
        path = f"tickets/{item}/actions/fixed"
        payload = {"actor": "worker", "note": "patched", "knowledge": _REPORT}
    else:
        flow = WorkflowEngine(state, knowledge=store)
        item = str(flow.create_task("Build it", "One change", for_you=FOR_YOU)["task_id"])
        flow.assign_task(item, "worker", assigned_by="human")
        gate = flow.submit_plan(
            item,
            "worker",
            risks=plain_risks(),
            parts=plain_parts(),
            summary="Make the one change the task asks for",
            steps=["Edit src/a.py"],
            inputs=["src/a.py"],
            outputs=["src/a.py"],
            test_plan=["pytest"],
            files_to_touch=["src/a.py"],
        )["gate"]["gate_id"]
        flow.decide_gate(gate, decision="approved", decided_by="human")
        path = f"tasks/{item}/actions/submit-work"
        payload = {
            "author": "worker",
            "summary": "done",
            "test_summary": "pytest: passed",
            "knowledge": _REPORT,
        }

    rt = build_daemon(port=0, config_path=cfg, interval_s=60.0)
    token = read_bearer_token(cfg)
    rt.server.start_background()
    try:
        conn_http = http.client.HTTPConnection("127.0.0.1", rt.port, timeout=10)
        conn_http.request(
            "POST",
            f"/v1/projects/demo/{path}",
            body=json.dumps(payload),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        response = conn_http.getresponse()
        assert response.status == 200, response.read()
        conn_http.close()
    finally:
        rt.stop()

    assert [row["record_id"] for row in store.needs_review_queue()] == ["gotcha-v1"]
    assert "The daemon keeps reports" in store.candidates_path.read_text(encoding="utf-8")


def test_build_daemon_does_not_notify_for_a_scratch_config(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    runtime = build_daemon(port=0, config_path=cfg, interval_s=60.0)
    assert runtime.scheduler._desktop_notify is None
