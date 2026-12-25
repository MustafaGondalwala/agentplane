"""``agentplane serve`` CLI command (K4, ADR-0002)."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import http.client
import os
import secrets
import shlex
import signal
import socket
import sys
import time
import webbrowser
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, TextIO

from agentplane.api.errors import ConfigUnreadableError
from agentplane.api.server import PID_HEADER
from agentplane.cli.project import (
    DEFAULT_PORT,
    config_blocked,
    configured_port,
    default_config_path,
    ensure_bearer_token,
    load_user_config,
)

__all__ = [
    "build_parser",
    "daemon_log_path",
    "daemon_pid_path",
    "daemon_runtime_dir",
    "dashboard_main",
    "main",
    "open_dashboard_link",
    "port_blocked",
    "port_busy_detail",
    "port_open",
    "start_detached",
]

_NEXT_DETACH = "agentplane serve --detach"
_NEXT_DASHBOARD = "agentplane dashboard"
# Cold import of the daemon stack on GHA macOS can exceed 20s before bind.
_WAIT_S = 45.0
# Extra time after the pidfile appears while build_daemon finishes.
_PORT_GRACE_S = 30.0
# How long a restart waits for the old daemon to leave its port, per signal.
_STOP_WAIT_S = 10.0
# When the port is open but daemon.log cannot be read or is gone, the banner can never
# appear in it: report success after this short wait instead of the whole start timeout.
_LOG_UNREADABLE_WAIT_S = 1.5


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


def _restart_command(port: int, config_path: Path | None) -> str:
    command = _NEXT_DASHBOARD
    if port != DEFAULT_PORT:
        command = f"{command} --port {port}"
    if config_path is not None:
        command = f"{command} --config {shlex.quote(str(config_path))}"
    return command


def _new_link_hint(port: int, config_path: Path | None) -> str:
    """How to get a dashboard link from a running daemon: restart it from a terminal.

    No request can ask the daemon for a code, so an agent with the bearer token
    cannot sign in as the human (ADR-0002 §8).
    """
    command = _restart_command(port, config_path)
    return f"for a new dashboard link, run in a terminal: {command}"


def port_open(port: int) -> bool:
    """True when something accepts TCP connections on ``127.0.0.1:port``."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def port_busy_detail(port: int, config_path: Path | None) -> str:
    """Say that ``port`` is taken, and both ways out."""
    config = default_config_path() if config_path is None else config_path
    return (
        f"port {port} is in use by another process. "
        f"next: agentplane init --port <free port> (saved as [daemon] port in {config}), "
        f"or stop the process on {port}, then {_NEXT_DETACH}"
    )


def port_blocked(port: int, config_path: Path | None) -> str | None:
    """Why no daemon can start on ``port``, or None when one can or is already running."""
    if read_daemon_pid(config_path) is not None or not port_open(port):
        return None
    return port_busy_detail(port, config_path)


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
    """Return the pid recorded in the daemon pidfile, or None when it is missing or dead.

    A pidfile that may not be read is not "no daemon": that would start a second one.
    """
    path = daemon_pid_path(config_path)
    try:
        raw = path.read_text(encoding="utf-8").strip()
        pid = int(raw.splitlines()[0]) if raw else 0
    except PermissionError as exc:
        raise config_blocked("read", path) from exc
    except (OSError, ValueError):
        return None
    if not _pid_alive(pid):
        return None
    return pid


def _listener_pid(port: int) -> int | None:
    """The pid the daemon on ``port`` names in its health answer, or None.

    No token is sent: the listener is not yet known to be agentplane.
    """
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2.0)
    try:
        conn.request("GET", "/v1/health")
        value = conn.getresponse().getheader(PID_HEADER)
        return int(value) if value else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def _stop_for_restart(
    pid: int, port: int, config_path: Path | None, link_to: TextIO | None
) -> str | None:
    """Stop the recorded daemon. Return why it was left alone, or None once it is gone."""
    command = _restart_command(port, config_path)
    if link_to is None or not link_to.isatty():
        # Without a terminal the new daemon prints no link: the human would lose the old one.
        return (
            f"nothing was stopped: the new dashboard link is shown only in a terminal. "
            f"next: run in a terminal: {command}"
        )
    if _listener_pid(port) != pid:
        # A stale pidfile may hold the pid of another program: no proof, no signal.
        return (
            f"nothing was stopped: the listener on port {port} does not say it is pid {pid}, "
            f"recorded in {daemon_pid_path(config_path)}. If that pid is your agentplane daemon, "
            f"started by an older version, stop it yourself once: kill {pid}, then run: {command}"
        )
    for signum in (signal.SIGTERM, signal.SIGKILL):
        with contextlib.suppress(OSError):
            os.kill(pid, signum)
        deadline = time.monotonic() + _STOP_WAIT_S
        while time.monotonic() < deadline:
            if not port_open(port):
                daemon_pid_path(config_path).unlink(missing_ok=True)
                return None
            time.sleep(0.05)
        # SIGKILL only a pid that still proves to be the daemon.
        if _listener_pid(port) != pid:
            break
    return f"port {port} did not close after stopping pid {pid}; no new daemon was started"


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for ``agentplane serve``."""
    parser = argparse.ArgumentParser(
        prog="agentplane serve",
        description="Run the local agentplane daemon (REST /v1, SSE, /mcp, dashboard, scheduler).",
    )
    parser.add_argument(
        "--port", type=int, help="Loopback port (default: [daemon] port in the config, else 8766)"
    )
    parser.add_argument(
        "--rotate",
        action="store_true",
        help="Rotate the bearer token and invalidate all active sessions.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=10.0,
        help="Scheduler sweep interval in seconds (default 10).",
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
    parser.add_argument(
        "--restart",
        action="store_true",
        help="With --detach, from a terminal: restart the daemon and print a new dashboard link.",
    )
    parser.add_argument("--detach-child", action="store_true", help=argparse.SUPPRESS)
    return parser


def start_detached(
    *,
    port: int,
    config_path: Path | None = None,
    interval_s: float = 10.0,
    rotate: bool = False,
    wait_s: float = _WAIT_S,
    link_to: TextIO | None = None,
    restart: bool = False,
    opener: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    """Start one background daemon, or report the one already recorded in the pidfile.

    A port held by some other process is refused. The detail string names the next command.

    When ``link_to`` is a terminal, a new daemon's one-time dashboard link is written
    there. The code reaches the daemon over a pipe, never through a file (ADR-0002 §8).
    ``opener`` is then called once with that link.

    ``restart`` stops the recorded daemon first, and only when the new link can be shown.
    """
    existing = read_daemon_pid(config_path)
    if existing is not None:
        # The running daemon records its port, which may not be the one asked for.
        running = int(load_user_config(config_path)["daemon"].get("port") or port)
        if restart:
            refused = _stop_for_restart(existing, running, config_path, link_to)
            if refused is not None:
                return {
                    "ok": False,
                    "already": True,
                    "pid": existing,
                    "detail": refused,
                    "next": _restart_command(running, config_path),
                }
            existing = None
    if existing is not None:
        hint = _new_link_hint(running, config_path)
        return {
            "ok": True,
            "already": True,
            "pid": existing,
            "detail": (
                f"daemon already running (pid {existing}) at http://127.0.0.1:{running}/; {hint}"
            ),
            "next": None,
        }
    if port_open(port):
        detail = port_busy_detail(port, config_path)
        return {"ok": False, "already": False, "pid": None, "detail": detail, "next": _NEXT_DETACH}
    directory = daemon_runtime_dir(config_path)
    log_path = daemon_log_path(config_path)
    try:
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        with log_path.open("a"):
            pass
    except PermissionError as exc:
        # Readable but not writable, as an app's sandbox may leave it.
        raise config_blocked("write", directory / log_path.name) from exc
    cmd = [
        sys.executable,
        "-u",
        # Keep the caller's directory, often an untrusted checkout, off sys.path.
        "-P",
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
    code = secrets.token_urlsafe(32) if link_to is not None and link_to.isatty() else ""
    log_offset = log_path.stat().st_size if log_path.is_file() else 0
    spawned = _spawn_detached(cmd, log_path, _daemon_child_env(), stdin_text=code)
    deadline = time.monotonic() + wait_s
    saw_pid = False
    # Since when daemon.log has been unreadable without a break. One failed read is not
    # "gone": the banner may still be on its way (tkt_c84f538f63).
    unreadable_since: float | None = None
    while time.monotonic() < deadline:
        pid = read_daemon_pid(config_path)
        if pid is not None:
            if not saw_pid:
                saw_pid = True
                # Pid is written before build_daemon; give the bind more time.
                deadline = max(deadline, time.monotonic() + _PORT_GRACE_S)
            if port_open(port):
                now = time.monotonic()
                if _log_readable(log_path):
                    unreadable_since = None
                elif unreadable_since is None:
                    unreadable_since = now
                log_gone = (
                    unreadable_since is not None
                    and now - unreadable_since >= _LOG_UNREADABLE_WAIT_S
                )
                if _log_ready(log_path, log_offset) or log_gone:
                    opened: bool | None = None
                    if code and link_to is not None:
                        link = f"http://127.0.0.1:{port}/pair#{code}"
                        link_to.write(f"Open dashboard: {link}\n")
                        link_to.flush()
                        if opener is not None:
                            opened = opener(link)
                    started: dict[str, Any] = {
                        "ok": True,
                        "already": False,
                        "pid": pid,
                        "detail": f"daemon started (pid {pid})",
                        "next": None,
                    }
                    if opened is not None:
                        started["opened"] = opened
                    return started
        time.sleep(0.05)
    detail = f"daemon did not stay up. next: {_NEXT_DETACH}"
    notes = [_child_status(spawned), _log_excerpt(log_path)]
    extra = "; ".join(note for note in notes if note)
    if extra:
        detail = f"{detail} ({extra})"
    _stop_spawned(spawned)
    return {"ok": False, "already": False, "pid": None, "detail": detail, "next": _NEXT_DETACH}


def _serve_foreground(
    args: argparse.Namespace, *, pair_code: str = "", record_pid: bool = False
) -> int:
    if os.environ.get("AGENTPLANE_DETACH_TRACE") == "1":
        os.write(1, b"daemon: import compose\n")
    from agentplane.cli.compose import build_daemon

    def _handle_signal(_signum: int, _frame: object) -> None:
        # The handler runs on the serve_forever thread, so calling shutdown() here would
        # wait for itself. Unwind instead; serve_forever stops the runtime on the way out.
        raise SystemExit(0)

    # Installed before the port opens, so a signal sent as soon as it does exits cleanly.
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    if os.environ.get("AGENTPLANE_DETACH_TRACE") == "1":
        os.write(1, b"daemon: build\n")
    runtime = build_daemon(
        port=args.port,
        rotate=args.rotate,
        interval_s=args.interval,
        config_path=args.config,
    )
    # Bind while still in the caller's session. Becoming a session leader first
    # left the macOS CI child running with the port closed.
    with contextlib.suppress(OSError):
        os.setsid()
    runtime.auth.register_pair_code(pair_code)
    lines = [f"agentplane daemon listening on http://127.0.0.1:{runtime.port}"]
    if sys.stdout.isatty():
        lines.append(f"Open dashboard: {runtime.pair_url}")
    else:
        lines.append("Dashboard link not written: stdout is not a terminal.")
        if not pair_code:
            lines.append(_new_link_hint(runtime.port, args.config))
    sys.stdout.write("\n".join(lines) + "\n")
    sys.stdout.flush()

    # A foreground daemon is recorded too, so that init and doctor see it. Only on the
    # configured port, which is where they look for it.
    pid_path = daemon_pid_path(args.config)
    record_pid = (
        record_pid
        and args.port == configured_port(args.config)
        and read_daemon_pid(args.config) is None
    )
    if record_pid:
        pid_path.parent.mkdir(parents=True, exist_ok=True)
        pid_path.write_text(f"{os.getpid()}\n", encoding="utf-8")
        os.chmod(pid_path, 0o600)
    try:
        runtime.serve_forever()
    finally:
        if record_pid and read_daemon_pid(args.config) == os.getpid():
            pid_path.unlink(missing_ok=True)
    return 0


def _daemon_child_env() -> dict[str, str]:
    """Environment for the detached process.

    Coverage tracers (``COVERAGE_*`` / ``COV_*``) make a second process touch the
    same data file. ``__PYVENV_LAUNCHER__`` makes the macOS venv stub re-exec and
    exit, which drops the server. The daemon is not part of test measurement.
    """
    skipped = ("COVERAGE_", "COV_")
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(skipped) and key != "__PYVENV_LAUNCHER__"
    }
    env["PYTHONUNBUFFERED"] = "1"
    env["AGENTPLANE_DETACH_TRACE"] = "1"
    return env


def _stop_spawned(pid: int) -> None:
    """Stop a child that did not become the daemon, so the next start is clean."""
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and _pid_alive(pid):
        time.sleep(0.05)
    if _pid_alive(pid):
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)


def _spawn_detached(
    cmd: list[str], log_path: Path, env: dict[str, str], *, stdin_text: str = ""
) -> int:
    """Start ``cmd`` with stdout and stderr on ``log_path`` and ``stdin_text`` on stdin.

    ``posix_spawn`` avoids ``fork`` from the calling process. The child becomes
    a session leader only after the port is open. ``setsid`` at spawn time is
    missing on Linux and left the macOS child running with the port closed.
    """
    fd_log = _above_stdio(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600))
    fd_in, fd_out = os.pipe()
    fd_in, fd_out = _above_stdio(fd_in), _above_stdio(fd_out)
    try:
        os.chmod(log_path, 0o600)
        # A short write fits the pipe buffer, so it does not wait for the child.
        os.write(fd_out, stdin_text.encode())
        os.close(fd_out)
        fd_out = -1
        actions = [
            (os.POSIX_SPAWN_DUP2, fd_in, 0),
            (os.POSIX_SPAWN_DUP2, fd_log, 1),
            (os.POSIX_SPAWN_DUP2, fd_log, 2),
            (os.POSIX_SPAWN_CLOSE, fd_log),
        ]
        return os.posix_spawn(cmd[0], cmd, env, file_actions=actions)
    finally:
        for fd in (fd_log, fd_in, fd_out):
            if fd >= 0:
                os.close(fd)


def _above_stdio(fd: int) -> int:
    """Move ``fd`` above 2: a caller may have closed a standard stream."""
    if fd > 2:
        return fd
    moved = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 3)
    os.close(fd)
    return moved


def _child_status(pid: int) -> str:
    """Reap ``pid`` if it has already exited. A live daemon is left running."""
    try:
        waited, status = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        return "launcher exited"
    if waited == 0:
        return "child still running"
    if os.WIFSIGNALED(status):
        return f"child signal {os.WTERMSIG(status)}"
    if os.WIFEXITED(status):
        return f"child exit {os.WEXITSTATUS(status)}"
    return f"child status {status}"


def _log_ready(path: Path, offset: int) -> bool:
    """True when the current daemon launch has flushed its listening and link banner."""
    if not path.is_file():
        return False
    try:
        size = path.stat().st_size
        start = offset if size >= offset else 0
        with path.open("rb") as handle:
            handle.seek(start)
            chunk = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return False
    return "Dashboard link not written:" in chunk or "Open dashboard:" in chunk


def _log_readable(path: Path) -> bool:
    """True when daemon.log exists and this process may read it."""
    try:
        with path.open("rb"):
            return True
    except OSError:
        return False


def _log_excerpt(path: Path, *, limit: int = 300) -> str:
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if len(text) <= limit:
        return text.replace("\n", " ")
    return text[-limit:].replace("\n", " ")


def _serve_child(args: argparse.Namespace) -> int:
    """Record this pid and serve until signaled. stdout already points at the log."""
    os.write(1, f"daemon child {os.getpid()} starting\n".encode())
    directory = daemon_runtime_dir(args.config)
    directory.mkdir(parents=True, exist_ok=True)
    pid_path = daemon_pid_path(args.config)
    pid_path.write_text(f"{os.getpid()}\n", encoding="utf-8")
    os.chmod(pid_path, 0o600)
    # Early breadcrumb so a crash during build_daemon still leaves a log line.
    sys.stdout.write(f"agentplane detach-child pid={os.getpid()} port={args.port}\n")
    sys.stdout.flush()
    pair_code = "" if os.isatty(0) else os.read(0, 256).decode("ascii", errors="ignore")
    return _serve_foreground(args, pair_code=pair_code)


def open_dashboard_link(url: str) -> bool:
    """Open ``url`` in the system browser. False when no browser starts."""
    try:
        return bool(webbrowser.open(url))
    except (webbrowser.Error, OSError):
        return False


def dashboard_main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``agentplane dashboard``: restart, print the link, open the browser."""
    parser = argparse.ArgumentParser(
        prog="agentplane dashboard",
        description=(
            "Restart the local daemon from a terminal, print a new one-time dashboard "
            "link, and open it in the browser."
        ),
    )
    parser.add_argument(
        "--port", type=int, help="Loopback port (default: [daemon] port in the config, else 8766)"
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to user config TOML (defaults to ~/.config/agentplane/config.toml).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    port = configured_port(args.config) if args.port is None else args.port
    command = _restart_command(port, args.config)
    if not sys.stdout.isatty():
        sys.stderr.write(
            "nothing was stopped: agentplane dashboard shows the new link only in a terminal. "
            f"next: run in a terminal: {command}\n"
        )
        return 1
    try:
        outcome = start_detached(
            port=port,
            config_path=args.config,
            link_to=sys.stdout,
            restart=True,
            opener=open_dashboard_link,
        )
    except ConfigUnreadableError as exc:
        sys.stderr.write(f"error [{exc.code}]: {exc.message}\n")
        return exc.cli_exit
    stream = sys.stdout if outcome["ok"] else sys.stderr
    stream.write(str(outcome["detail"]) + "\n")
    if outcome["ok"] and outcome.get("opened") is False:
        sys.stdout.write("The browser did not open. Open the link above.\n")
    return 0 if outcome["ok"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``agentplane serve``."""
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        return _run(args)
    except ConfigUnreadableError as exc:
        sys.stderr.write(f"error [{exc.code}]: {exc.message}\n")
        return exc.cli_exit


def _run(args: argparse.Namespace) -> int:
    if args.port is None:
        args.port = configured_port(args.config)
    if args.detach_child:
        return _serve_child(args)
    if args.restart and (args.rotate or not args.detach):
        sys.stderr.write("--restart goes with --detach and without --rotate\n")
        return 2
    if args.rotate and (read_daemon_pid(args.config) is not None or port_open(args.port)):
        # A second daemon cannot start here. The running one re-reads the token.
        ensure_bearer_token(args.config, rotate=True)
        sys.stdout.write(
            "bearer token rotated; no new daemon started. A running agentplane daemon "
            "drops the old token and all sessions on its next request.\n"
        )
        return 0
    if args.detach:
        outcome = start_detached(
            port=args.port,
            config_path=args.config,
            interval_s=args.interval,
            rotate=args.rotate,
            link_to=sys.stdout,
            restart=args.restart,
        )
        stream = sys.stdout if outcome["ok"] else sys.stderr
        stream.write(str(outcome["detail"]) + "\n")
        return 0 if outcome["ok"] else 1
    if port_open(args.port):
        sys.stderr.write(port_busy_detail(args.port, args.config) + "\n")
        return 1
    return _serve_foreground(args, record_pid=True)


if __name__ == "__main__":
    raise SystemExit(main())
