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

import pytest

from agentplane.cli.compose import build_daemon
from agentplane.cli.listen import listener_pid_path
from agentplane.cli.main import main
from agentplane.cli.project import add_project, ensure_bearer_token, read_bearer_token
from agentplane.cli.serve import build_parser, port_open, read_daemon_pid, start_detached
from agentplane.services.clock import utc_now
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo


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
    assert args.port == 8766
    assert args.rotate is False
    assert args.interval == 15.0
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
        ["--config", str(cfg), "init", str(repo), "--id", "demo"],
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


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT], ids=["sigterm", "sigint"])
def test_signal_stops_the_foreground_daemon(tmp_path: Path, signum: int) -> None:
    port = _free_port()
    argv = ["-m", "agentplane.cli.serve", "--port", str(port), "--config"]
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, *argv, str(tmp_path / "config.toml")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 30.0
        while not port_open(port) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert port_open(port)
        proc.send_signal(signum)
        assert proc.wait(timeout=8.0) == 0
        assert not port_open(port)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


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
