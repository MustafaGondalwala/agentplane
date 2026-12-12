"""``agentplane serve`` CLI command (K4, ADR-0002)."""

from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from agentplane.cli.compose import build_daemon
from agentplane.cli.project import DEFAULT_PORT, default_config_path

__all__ = [
    "build_parser",
    "daemon_log_path",
    "daemon_pid_path",
    "daemon_runtime_dir",
    "main",
    "port_open",
    "start_detached",
]

_NEXT_DETACH = "agentplane serve --detach"
# Cold import of the daemon stack on GHA macOS regularly exceeds 5s.
_WAIT_S = 20.0


def daemon_runtime_dir(config_path: Path | None) -> Path:
    """Directory that holds the one machine-wide daemon pidfile and log."""
    path = default_config_path() if config_path is None else config_path
    return path.expanduser().resolve().parent


def daemon_pid_path(config_path: Path | None) -> Path:
    """Pidfile for the detached daemon. One per config directory, not per repo."""
    return daemon_runtime_dir(config_path) / "daemon.pid"


def daemon_log_path(config_path: Path | None) -> Path:
    """Log file the detached daemon writes."""
    return daemon_runtime_dir(config_path) / "daemon.log"


def port_open(port: int) -> bool:
    """True when something accepts TCP connections on ``127.0.0.1:port``."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_daemon_pid(config_path: Path | None) -> int | None:
    """Return the pid recorded in the daemon pidfile, or None when it is missing or dead."""
    path = daemon_pid_path(config_path)
    if not path.is_file():
        return None
    try:
        raw = path.read_text(encoding="utf-8").strip()
        pid = int(raw.splitlines()[0]) if raw else 0
    except (OSError, ValueError):
        return None
    if not _pid_alive(pid):
        return None
    return pid


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for ``agentplane serve``."""
    parser = argparse.ArgumentParser(
        prog="agentplane serve",
        description="Run the local agentplane daemon (REST /v1, SSE, /mcp, dashboard, scheduler).",
    )
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help="Loopback port (default 8766)"
    )
    parser.add_argument(
        "--rotate",
        action="store_true",
        help="Rotate the bearer token and invalidate all active sessions.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=15.0,
        help="Scheduler sweep interval in seconds (default 15).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to user config TOML (defaults to ~/.config/agentplane/config.toml).",
    )
    parser.add_argument(
        "--detach",
        action="store_true",
        help="Start the daemon in the background (pidfile and log under the config directory).",
    )
    parser.add_argument("--detach-child", action="store_true", help=argparse.SUPPRESS)
    return parser


def start_detached(
    *,
    port: int,
    config_path: Path | None = None,
    interval_s: float = 15.0,
    rotate: bool = False,
    wait_s: float = _WAIT_S,
) -> dict[str, Any]:
    """Start one background daemon, or report the one already recorded in the pidfile.

    A port held by some other process is refused. The detail string names the next command.
    """
    existing = read_daemon_pid(config_path)
    if existing is not None:
        return {
            "ok": True,
            "already": True,
            "pid": existing,
            "detail": f"daemon already running (pid {existing})",
            "next": None,
        }
    if port_open(port):
        detail = (
            f"port {port} is in use by another process. "
            f"next: stop the process on {port}, then {_NEXT_DETACH}"
        )
        return {"ok": False, "already": False, "pid": None, "detail": detail, "next": _NEXT_DETACH}
    directory = daemon_runtime_dir(config_path)
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    log_path = daemon_log_path(config_path)
    cmd = [
        sys.executable,
        "-m",
        "agentplane.cli.serve",
        "--detach-child",
        "--port",
        str(port),
        "--interval",
        str(interval_s),
    ]
    if rotate:
        cmd.append("--rotate")
    if config_path is not None:
        cmd.extend(["--config", str(config_path)])
    log_handle = log_path.open("ab")
    try:
        os.chmod(log_path, 0o600)
        proc = subprocess.Popen(  # noqa: S603 - argv is this interpreter plus fixed module args
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=_daemon_child_env(),
        )
    finally:
        log_handle.close()
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        pid = read_daemon_pid(config_path)
        if pid is not None and port_open(port):
            return {
                "ok": True,
                "already": False,
                "pid": pid,
                "detail": f"daemon started (pid {pid})",
                "next": None,
            }
        time.sleep(0.05)
    # Timed out or child exited: stop a lingering child so the next attempt is clean.
    if proc.poll() is None:
        try:
            os.kill(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            try:
                os.kill(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    detail = f"daemon did not stay up. next: {_NEXT_DETACH}"
    excerpt = _log_excerpt(log_path)
    if excerpt:
        detail = f"{detail} ({excerpt})"
    return {"ok": False, "already": False, "pid": None, "detail": detail, "next": _NEXT_DETACH}


def _serve_foreground(args: argparse.Namespace) -> int:
    runtime = build_daemon(
        port=args.port,
        rotate=args.rotate,
        interval_s=args.interval,
        config_path=args.config,
    )
    sys.stdout.write(f"agentplane daemon listening on http://127.0.0.1:{runtime.port}\n")
    sys.stdout.write(f"Open dashboard: {runtime.pair_url}\n")
    sys.stdout.flush()

    def _handle_signal(_signum: int, _frame: object) -> None:
        runtime.stop()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    runtime.serve_forever()
    return 0


def _daemon_child_env() -> dict[str, str]:
    """Environment for the detached process.

    Coverage tracers in the parent (``COVERAGE_*`` / ``COV_*``) deadlock or exit
    the child on macOS when two processes share one data file. The daemon is not
    part of the test measurement.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("COVERAGE_") and not key.startswith("COV_")
    }
    # Line-buffer the listen banner into daemon.log (empty logs hid GHA failures).
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _log_excerpt(path: Path, *, limit: int = 300) -> str:
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if len(text) <= limit:
        return text.replace("\n", " ")
    return text[-limit:].replace("\n", " ")


def _serve_child(args: argparse.Namespace) -> int:
    """Record this pid and serve until signaled. stdout already points at the log."""
    directory = daemon_runtime_dir(args.config)
    directory.mkdir(parents=True, exist_ok=True)
    pid_path = daemon_pid_path(args.config)
    pid_path.write_text(f"{os.getpid()}\n", encoding="utf-8")
    os.chmod(pid_path, 0o600)
    # Early breadcrumb so a crash during build_daemon still leaves a log line.
    sys.stdout.write(f"agentplane detach-child pid={os.getpid()} port={args.port}\n")
    sys.stdout.flush()
    return _serve_foreground(args)


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``agentplane serve``."""
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.detach_child:
        return _serve_child(args)
    if args.detach:
        outcome = start_detached(
            port=args.port,
            config_path=args.config,
            interval_s=args.interval,
            rotate=args.rotate,
        )
        stream = sys.stdout if outcome["ok"] else sys.stderr
        stream.write(str(outcome["detail"]) + "\n")
        return 0 if outcome["ok"] else 1
    return _serve_foreground(args)


if __name__ == "__main__":
    raise SystemExit(main())
