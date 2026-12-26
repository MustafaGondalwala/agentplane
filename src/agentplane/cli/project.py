"""User config, multi-project registry, and ADR-0003 explicit project resolution.

Every interface (CLI, daemon HTTP routes, MCP sessions, hooks) resolves the target
project through ``resolve_project`` so there is never a silent default board.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import secrets
import shlex
import sqlite3
import stat
import subprocess
import tempfile
import threading
import time
import tomllib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentplane.api.errors import (
    ApiError,
    ConfigUnreadableError,
    ForbiddenError,
    NotFoundError,
    ProjectMismatchError,
    ProjectRequiredError,
)
from agentplane.services.clock import Clock, utc_now
from agentplane.services.knowledge import KnowledgeStore
from agentplane.storage.db import database_file, read_connection
from agentplane.storage.repo_paths import is_inside, require_inside
from agentplane.storage.repositories import settings as settings_repo

__all__ = [
    "DEFAULT_PORT",
    "STATE_IGNORES",
    "ProjectIdInUseError",
    "ProjectRecord",
    "ResolvedProject",
    "UserConfigLockError",
    "add_project",
    "config_blocked",
    "configured_port",
    "default_config_path",
    "ensure_bearer_token",
    "ensure_state_gitignore",
    "format_project_banner",
    "get_project",
    "is_registered",
    "knowledge_store",
    "linked_work_main",
    "list_projects",
    "load_user_config",
    "may_be_folder",
    "modules_toml_text",
    "preview_project_id",
    "read_bearer_token",
    "refuse_symlinked_state_dir",
    "remove_project",
    "resolve_project",
    "set_daemon_autostart",
    "unreadable_reason",
]

DEFAULT_PORT = 8766
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
# TOML basic strings may not hold these raw.
_TOML_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
# How long a writer waits for the user config lock before it gives up with a message.
_LOCK_TIMEOUT_SECONDS = 5.0
_LOCK_POLL_SECONDS = 0.05
# One in-process lock per config path, and per path the (depth, fd) this process holds.
_thread_locks: dict[str, threading.RLock] = {}
_thread_locks_guard = threading.Lock()
_held_file_locks: dict[str, tuple[int, int]] = {}


class UserConfigLockError(ApiError):
    """Another agentplane process kept the user config locked for longer than the wait."""

    code = "config_locked"


@dataclass(frozen=True, slots=True)
class ProjectRecord:
    """One project registered in ``~/.config/agentplane/config.toml``."""

    id: str
    name: str
    repo_path: Path
    state_dir: Path
    db_path: Path

    def to_summary(self) -> dict[str, str]:
        return {
            "id": self.id,
            "name": self.name,
            "repo_path": str(self.repo_path),
            "state_dir": str(self.state_dir),
            "db_path": str(self.db_path),
        }


@dataclass(frozen=True, slots=True)
class ResolvedProject:
    """Resolved target project together with the source that selected it (ADR-0003)."""

    id: str
    name: str
    repo_path: Path
    state_dir: Path
    db_path: Path
    source: str

    def to_meta(self) -> dict[str, str]:
        return {"id": self.id, "name": self.name, "source": self.source}


def default_config_path() -> Path:
    """Return the user-level agentplane config file path."""
    return Path.home() / ".config" / "agentplane" / "config.toml"


def _toml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    escaped = _TOML_CONTROL_RE.sub(lambda match: f"\\u{ord(match.group()):04x}", escaped)
    return f'"{escaped}"'


def _dump_user_config(doc: Mapping[str, Any]) -> str:
    lines: list[str] = []
    daemon = doc.get("daemon")
    if isinstance(daemon, Mapping):
        lines.append("[daemon]")
        if daemon.get("bearer_token") is not None:
            lines.append(f"bearer_token = {_toml_quote(str(daemon['bearer_token']))}")
        if daemon.get("port") is not None:
            lines.append(f"port = {int(daemon['port'])}")
        if daemon.get("autostart") is not None:
            lines.append(f"autostart = {'true' if daemon['autostart'] else 'false'}")
        lines.append("")

    projects = doc.get("projects")
    if isinstance(projects, Mapping):
        for pid in sorted(projects):
            proj = projects[pid]
            if not isinstance(proj, Mapping):
                continue
            lines.append(f"[projects.{pid}]")
            for key in ("name", "repo_path", "state_dir", "db_path"):
                if proj.get(key) is not None:
                    lines.append(f"{key} = {_toml_quote(str(proj[key]))}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def config_blocked(action: str, path: Path) -> ConfigUnreadableError:
    """The one message for a file next to the user config that may not be read or written."""
    step = f"allow this app to {action} {path.parent}, then run the command again"
    return ConfigUnreadableError(
        f"cannot {action} {path}: access is blocked, often by the sandbox of the app that runs "
        f"this terminal. next: {step} (docs/guide/sandboxed-apps.md)",
        details={"path": str(path), "allow": str(path.parent), "next": step},
    )


def load_user_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load the user TOML config, returning an empty structure when absent."""
    path = config_path or default_config_path()
    try:
        # Only a missing file is empty. ``is_file`` would call a blocked one missing, and
        # the next writer would overwrite it.
        if not stat.S_ISREG(path.stat().st_mode):
            return {"daemon": {}, "projects": {}}
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (FileNotFoundError, NotADirectoryError):
        return {"daemon": {}, "projects": {}}
    except OSError as exc:
        raise config_blocked("read", path) from exc
    raw_daemon = data.get("daemon")
    raw_projects = data.get("projects")
    daemon = dict(raw_daemon) if isinstance(raw_daemon, dict) else {}
    projects = dict(raw_projects) if isinstance(raw_projects, dict) else {}
    return {"daemon": daemon, "projects": projects}


def _save_user_config(doc: Mapping[str, Any], config_path: Path | None = None) -> Path:
    path = config_path or default_config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        # A temporary file per writer: a shared name lets one writer rename it away from another.
        fd, name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
        tmp = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(_dump_user_config(doc))
            os.chmod(tmp, 0o600)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
        os.chmod(path, 0o600)
    except PermissionError as exc:
        raise config_blocked("write", path) from exc
    return path


def _take_file_lock(path: Path) -> int:
    """Lock the sibling ``.<name>.lock`` file for other processes; return its descriptor.

    The kernel releases ``flock`` when the process exits, even after SIGKILL, so a
    dead writer never leaves the config locked.
    """
    lock_path = path.with_name(f".{path.name}.lock")
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        raise config_blocked("lock", lock_path) from exc
    deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise UserConfigLockError(
                        f"the user config {path} is locked by another agentplane process; "
                        "wait a few seconds and run the command again",
                        details={"path": str(path)},
                    ) from None
                time.sleep(_LOCK_POLL_SECONDS)
    except BaseException:
        os.close(fd)
        raise


@contextmanager
def _user_config_lock(config_path: Path | None = None) -> Iterator[None]:
    """Hold the user config for one load, change and save, across threads and processes.

    A per-path ``RLock`` serialises threads and lets one locked call run another in the
    same thread. ``flock`` on a sibling file serialises processes. It is taken once per
    thread, at the outermost call, so nested calls never wait for themselves.
    """
    path = config_path or default_config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise config_blocked("write", path) from exc
    key = str(path)
    with _thread_locks_guard:
        thread_lock = _thread_locks.setdefault(key, threading.RLock())
    if not thread_lock.acquire(timeout=_LOCK_TIMEOUT_SECONDS):
        raise UserConfigLockError(
            f"the user config {path} is busy in this process; wait a few seconds and retry",
            details={"path": key},
        )
    try:
        depth, fd = _held_file_locks.get(key, (0, -1))
        if depth == 0:
            fd = _take_file_lock(path)
        _held_file_locks[key] = (depth + 1, fd)
        try:
            yield
        finally:
            depth, fd = _held_file_locks[key]
            if depth == 1:
                del _held_file_locks[key]
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)
            else:
                _held_file_locks[key] = (depth - 1, fd)
    finally:
        thread_lock.release()


def configured_port(config_path: Path | None = None) -> int:
    """The daemon port in the user config, or the default when none is recorded."""
    return int(load_user_config(config_path)["daemon"].get("port") or DEFAULT_PORT)


def set_daemon_autostart(enabled: bool, config_path: Path | None = None) -> None:
    """Record whether ``init`` installed a login/user service for the daemon."""
    with _user_config_lock(config_path):
        doc = load_user_config(config_path)
        daemon = dict(doc.get("daemon") or {})
        daemon["autostart"] = bool(enabled)
        doc["daemon"] = daemon
        _save_user_config(doc, config_path)


def read_bearer_token(config_path: Path | None = None) -> str | None:
    """Return the configured daemon bearer token, or None if not yet generated."""
    doc = load_user_config(config_path)
    token = doc.get("daemon", {}).get("bearer_token")
    return str(token) if token else None


def ensure_bearer_token(
    config_path: Path | None = None, *, rotate: bool = False, port: int | None = None
) -> str:
    """Return the daemon bearer token, generating and saving it (mode 0600) if needed."""
    # A token that is already stored needs no write, so a reader in a sandbox still works.
    existing_doc = load_user_config(config_path)
    existing_token = (existing_doc.get("daemon") or {}).get("bearer_token")
    if existing_token and not rotate and port is None:
        return str(existing_token)
    with _user_config_lock(config_path):
        doc = load_user_config(config_path)
        daemon = dict(doc.get("daemon") or {})
        existing = daemon.get("bearer_token")
        if existing and not rotate and port is None:
            return str(existing)
        token = secrets.token_urlsafe(32) if (rotate or not existing) else str(existing)
        daemon["bearer_token"] = token
        daemon["port"] = int(port if port is not None else daemon.get("port") or DEFAULT_PORT)
        doc["daemon"] = daemon
        _save_user_config(doc, config_path)
        return token


def refuse_symlinked_state_dir(path: Path) -> None:
    """Raise ``ForbiddenError`` when ``path`` or ``path/.agentplane`` is a symlinked state dir.

    ``path`` is a repository or its ``.agentplane``. A repository can ship that name
    as a link, which would send database writes and ``uninstall --purge`` elsewhere.
    """
    for candidate in (path, path / ".agentplane"):
        if candidate.name != ".agentplane":
            continue
        linked = False
        # An entry that may not be looked at cannot be read or written through either, and
        # Python 3.14 answers False for it by itself.
        with suppress(OSError):
            linked = candidate.is_symlink()
        if linked:
            raise ForbiddenError(
                f"{candidate} is a symlink; .agentplane must be a real directory",
                details={"path": str(candidate)},
            )


def _followed(path: Path | str) -> Path:
    """``path`` absolute with links followed; only made absolute when a link loops."""
    given = Path(path).expanduser()
    try:
        return given.resolve()
    except (OSError, RuntimeError):  # Python 3.12 and older raise on a looping link
        return given.absolute()


def unreadable_reason(state_dir: Path) -> str:
    """Why this process cannot read the board in ``state_dir``.

    Empty when it can, or when there is no board yet.
    """
    database = database_file(state_dir)
    try:
        next(state_dir.iterdir(), None)
        database.stat()
    except FileNotFoundError:
        return ""
    except OSError as exc:
        return exc.strerror or type(exc).__name__
    return "" if os.access(database, os.R_OK) else "Permission denied"


def may_be_folder(path: Path) -> bool:
    """True when ``path`` is a folder, or may be one this process is not allowed to see."""
    try:
        return stat.S_ISDIR(path.stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True


def _record_from_entry(pid: str, entry: Mapping[str, Any]) -> ProjectRecord:
    """The record for one registry entry. It never fails on the state of its folder."""
    repo = _followed(str(entry["repo_path"]))
    state_dir = _followed(str(entry.get("state_dir") or (repo / ".agentplane")))
    db_path = _followed(str(entry.get("db_path") or (state_dir / "plane.db")))
    return ProjectRecord(
        id=pid,
        name=str(entry.get("name") or pid),
        repo_path=repo,
        state_dir=state_dir,
        db_path=db_path,
    )


def list_projects(config_path: Path | None = None) -> list[ProjectRecord]:
    """Return all registered projects sorted by id."""
    doc = load_user_config(config_path)
    projects = doc.get("projects") or {}
    return [
        _record_from_entry(pid, entry)
        for pid, entry in sorted(projects.items())
        if isinstance(entry, Mapping)
    ]


def get_project(project_id: str, config_path: Path | None = None) -> ProjectRecord:
    """Return one registered project by id, or raise ``NotFoundError``."""
    doc = load_user_config(config_path)
    entry = (doc.get("projects") or {}).get(project_id)
    if not isinstance(entry, Mapping):
        raise NotFoundError(f"unknown project: {project_id}", details={"project_id": project_id})
    return _record_from_entry(project_id, entry)


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-_")
    return slug or "project"


def _state_dir_record(state_dir: Path, projects: Mapping[str, Any]) -> ProjectRecord | None:
    """Return the registry entry that owns ``state_dir``, if any."""
    for pid, entry in sorted(projects.items()):
        if isinstance(entry, Mapping):
            record = _record_from_entry(pid, entry)
            if record.state_dir == state_dir:
                return record
    return None


def _unused_id(repo: Path, projects: Mapping[str, Any]) -> str:
    """Return the id for an unregistered repository: never another project's id."""
    slug = _slugify(repo.name)
    if slug not in projects:
        return slug
    digest = hashlib.sha256(str(repo).encode("utf-8")).hexdigest()[:6]
    return f"{slug[:57]}-{digest}"


def is_registered(resolved: ResolvedProject, config_path: Path | None = None) -> bool:
    """Return True when the registry maps ``resolved.id`` to the same state directory."""
    entry = (load_user_config(config_path).get("projects") or {}).get(resolved.id)
    if not isinstance(entry, Mapping):
        return False
    return _record_from_entry(resolved.id, entry).state_dir == resolved.state_dir


class ProjectIdInUseError(ValueError):
    """The requested project id belongs to another repository."""


def _refuse_unviewable(state_dir: Path) -> None:
    """Raise ``PermissionError`` for a folder this user may not even look into.

    Such a folder is not registered: nothing in it could be read or written.
    """
    try:
        state_dir.lstat()
    except PermissionError:
        raise
    except OSError:
        return  # not there yet, or a looping link: registered as before


def preview_project_id(
    repo_path: Path, project_id: str | None = None, config_path: Path | None = None
) -> str:
    """The id :func:`add_project` would give ``repo_path``, refused as it would refuse it.

    Writes nothing, so ``init`` can show its changes before it is allowed to make them.
    """
    repo = repo_path.resolve()
    _refuse_unviewable(repo / ".agentplane")
    projects = dict(load_user_config(config_path).get("projects") or {})
    return _choose_id(repo, repo / ".agentplane", projects, project_id)


def _choose_id(
    repo: Path, state_dir: Path, projects: Mapping[str, Any], project_id: str | None
) -> str:
    if project_id:
        pid = project_id.strip()
        other = projects.get(pid)
        if isinstance(other, Mapping):
            holder = _record_from_entry(pid, other)
            if holder.state_dir != state_dir and may_be_folder(holder.repo_path):
                raise ProjectIdInUseError(
                    f"project id {pid!r} belongs to {holder.repo_path}; pass another --id "
                    f"or run: agentplane project remove {pid}"
                )
    else:
        registered = _state_dir_record(state_dir, projects)
        pid = registered.id if registered else _unused_id(repo, projects)
    if not _ID_RE.match(pid):
        raise ValueError(f"invalid project id: {pid!r}")
    return pid


def add_project(
    repo_path: Path | str,
    *,
    project_id: str | None = None,
    name: str | None = None,
    config_path: Path | None = None,
) -> ProjectRecord:
    """Register a repository in the user-level project registry.

    Without ``project_id`` a registered repository keeps its id, and a new one gets
    an id that no other project uses. An explicit ``project_id`` that belongs to
    another existing repository raises ``ValueError``.
    """
    refuse_symlinked_state_dir(Path(repo_path).expanduser())
    repo = Path(repo_path).expanduser().resolve()
    if repo.name == ".agentplane":
        state_dir = repo
        repo = repo.parent
    else:
        state_dir = repo / ".agentplane"
    _refuse_unviewable(state_dir)
    with _user_config_lock(config_path):
        doc = load_user_config(config_path)
        projects = dict(doc.get("projects") or {})
        registered = _state_dir_record(state_dir, projects)
        pid = _choose_id(repo, state_dir, projects, project_id)
        kept = registered.name if registered and registered.id == pid else None
        display = (name or kept or repo.name or pid).strip()
        db_path = state_dir / "plane.db"

        projects[pid] = {
            "name": display,
            "repo_path": str(repo),
            "state_dir": str(state_dir),
            "db_path": str(db_path),
        }
        doc["projects"] = projects
        _save_user_config(doc, config_path)
    return ProjectRecord(id=pid, name=display, repo_path=repo, state_dir=state_dir, db_path=db_path)


def remove_project(project_id: str, config_path: Path | None = None) -> bool:
    """Remove a project from the user-level registry; returns True if it existed."""
    with _user_config_lock(config_path):
        doc = load_user_config(config_path)
        projects = dict(doc.get("projects") or {})
        if project_id not in projects:
            return False
        del projects[project_id]
        doc["projects"] = projects
        _save_user_config(doc, config_path)
        return True


def _resolved_from_record(record: ProjectRecord, source: str) -> ResolvedProject:
    """Resolve a registered project, refusing one whose ``.agentplane`` became a symlink."""
    refuse_symlinked_state_dir(record.repo_path / ".agentplane")
    return ResolvedProject(
        id=record.id,
        name=record.name,
        repo_path=record.repo_path,
        state_dir=record.state_dir,
        db_path=record.db_path,
        source=source,
    )


def _resolve_path_candidate(
    raw: Path | str, *, source: str, config_path: Path | None
) -> ResolvedProject:
    refuse_symlinked_state_dir(Path(raw).expanduser())
    candidate = Path(raw).expanduser().resolve()
    if candidate.name == ".agentplane":
        state_dir = candidate
        repo = candidate.parent
    else:
        state_dir = candidate / ".agentplane"
        repo = candidate
    projects = load_user_config(config_path).get("projects") or {}
    # AGENT_PLANE_DIR may name a registered state directory with any folder name.
    record = _state_dir_record(candidate, projects) or _state_dir_record(state_dir, projects)
    if record:
        return _resolved_from_record(record, source)
    return ResolvedProject(
        id=_unused_id(repo, projects),
        name=repo.name or "project",
        repo_path=repo,
        state_dir=state_dir,
        db_path=state_dir / "plane.db",
        source=source,
    )


def _main_checkout(root: Path) -> Path | None:
    """Return the main checkout when ``root`` is the top of a linked git worktree."""
    pointer = root / ".git"
    try:
        if not pointer.is_file():
            return None
        text = pointer.read_text(encoding="utf-8").strip()
        if not text.startswith("gitdir:"):
            return None
        git_dir = (root / text.removeprefix("gitdir:").strip()).resolve()
        common = git_dir.parent.parent
        if git_dir.parent.name != "worktrees" or common.name != ".git":
            return None
        # The repository's own record must point back, so a copied or crafted
        # ``.git`` file cannot send a directory to another project's board.
        back = (git_dir / "gitdir").read_text(encoding="utf-8").strip()
        if (git_dir / back).resolve() != pointer.resolve():
            return None
    except (OSError, UnicodeDecodeError):
        return None
    return common.parent


def linked_work_main(folder: Path) -> Path | None:
    """Return the main checkout when ``folder`` is a linked worktree or inside one."""
    cur = folder.expanduser().resolve()
    for parent in (cur, *cur.parents):
        if (parent / ".git").exists():
            return _main_checkout(parent)
    return None


def _walk_up_for_agentplane(cwd: Path, config_path: Path | None) -> Path | None:
    """Return the nearest ``.agentplane``, preferring the main checkout's over a worktree's.

    A worktree checks out the tracked files under ``.agentplane``, so it has a directory
    of its own with no board in it. It keeps that one only if the registry names it.
    """
    cur = cwd.expanduser().resolve()
    for parent in (cur, *cur.parents):
        main = _main_checkout(parent)
        if main is not None and (main / ".agentplane").is_dir():
            projects = load_user_config(config_path).get("projects") or {}
            if _state_dir_record((parent / ".agentplane").resolve(), projects) is None:
                return main / ".agentplane"
        if (parent / ".agentplane").is_dir():
            return parent / ".agentplane"
    return None


def _is_listed(state_dir: Path, projects: Mapping[str, Any]) -> bool:
    """True when a registry entry names ``state_dir``: the same folder, however it is spelled."""
    for pid, entry in projects.items():
        if isinstance(entry, Mapping):
            with suppress(OSError):  # an entry whose folder is gone
                if _record_from_entry(pid, entry).state_dir.samefile(state_dir):
                    return True
    return False


def _set_up_by_init(state_dir: Path) -> bool:
    """True when ``init`` set up the board here. A board that cannot be read counts as one.

    Only ``init`` records ``project_name``. This reads the board and writes nothing.
    """
    if not database_file(state_dir).is_file():
        return False
    try:
        with read_connection(state_dir, allow_older=True) as conn:
            return settings_repo.get_setting(conn, "project_name") != ""
    except sqlite3.OperationalError as exc:
        return "no such table" not in str(exc)  # an empty file is not a board yet
    except (sqlite3.Error, OSError, RuntimeError):  # broken, blocked or newer
        return True


def _refuse_unlisted_board(state_dir: Path, config_path: Path | None) -> None:
    """Stop a command that reached a board in use only through the current folder.

    A temporary HOME moves the user config, not the walk-up, so without this a trial run
    inside a repository works on the real board. The ``next:`` step is for the trial alone:
    a chat does what that line says, and ``init`` would add the board to its config.
    """
    projects = load_user_config(config_path).get("projects") or {}
    if _is_listed(state_dir, projects) or not _set_up_by_init(state_dir):
        return
    repo = state_dir.parent
    config = config_path or default_config_path()
    owner = f"agentplane init {shlex.quote(str(repo))}"
    step = f"work in a folder outside {repo}"
    raise ProjectRequiredError(
        f"not run, nothing written: {config} does not list the board in {repo}, so this may be "
        f"a trial reaching a board in use. For the person who owns this board, not for an "
        f"agent: {owner} lists it again. next: {step}",
        details={"repo_path": str(repo), "config": str(config), "next": step},
    )


def resolve_project(
    *,
    project_arg: str | None = None,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    config_path: Path | None = None,
) -> ResolvedProject:
    """Resolve the target project per ADR-0003: flag -> AGENT_PLANE_DIR -> cwd walk-up.

    Refuses mismatches between explicit flag and ``AGENT_PLANE_DIR`` (exit 65 / HTTP 409).
    Raises ``ProjectRequiredError`` (exit 66 / HTTP 400) when no project can be resolved,
    or when the walk-up reaches a board in use that the user config does not list.
    """
    environ = env if env is not None else os.environ
    flag_resolved: ResolvedProject | None = None
    if project_arg:
        raw_arg = project_arg.strip()
        if raw_arg:
            doc = load_user_config(config_path)
            entry = (doc.get("projects") or {}).get(raw_arg)
            if isinstance(entry, Mapping):
                flag_resolved = _resolved_from_record(
                    _record_from_entry(raw_arg, entry), f"--project {raw_arg}"
                )
            else:
                if not Path(raw_arg).expanduser().exists():
                    raise NotFoundError(
                        f"unknown project: {raw_arg}",
                        details={"project_id": raw_arg},
                    )
                flag_resolved = _resolve_path_candidate(
                    raw_arg, source=f"--project {raw_arg}", config_path=config_path
                )

    env_val = (environ.get("AGENT_PLANE_DIR") or "").strip()
    env_resolved = (
        _resolve_path_candidate(env_val, source="env AGENT_PLANE_DIR", config_path=config_path)
        if env_val
        else None
    )

    if flag_resolved and env_resolved and flag_resolved.state_dir != env_resolved.state_dir:
        raise ProjectMismatchError(
            f"project mismatch: {flag_resolved.source} ({flag_resolved.state_dir}) "
            f"conflicts with {env_resolved.source} ({env_resolved.state_dir})",
            details={
                "flag_source": flag_resolved.source,
                "flag_state_dir": str(flag_resolved.state_dir),
                "env_source": env_resolved.source,
                "env_state_dir": str(env_resolved.state_dir),
            },
        )

    if flag_resolved is not None:
        return flag_resolved
    if env_resolved is not None:
        return env_resolved

    walked = _walk_up_for_agentplane(cwd or Path.cwd(), config_path)
    if walked is not None:
        resolved = _resolve_path_candidate(
            walked, source=f"cwd {walked.parent}", config_path=config_path
        )
        _refuse_unlisted_board(resolved.state_dir, config_path)
        return resolved

    raise ProjectRequiredError(
        "no project resolved: pass --project <path-or-id>, set AGENT_PLANE_DIR, "
        "or run inside a directory containing .agentplane/"
    )


def format_project_banner(resolved: ResolvedProject) -> str:
    """Format the human-readable project banner line required by ADR-0003 §4."""
    return f"project: {resolved.name} (source: {resolved.source})"


# What is local to one machine (ADR-0005). ``backups/`` holds copies of client
# config files, which can contain the daemon token.
STATE_IGNORES = (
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
    # Copied message text can land here; it is machine-local, never shared (ADR-0005).
    "knowledge/candidates.jsonl",
)


_CANDIDATES_REL = ".agentplane/knowledge/candidates.jsonl"


def candidates_git_notice(repo: Path) -> str | None:
    """The one command for the human when git already tracks candidates.jsonl, else ``None``.

    Read-only: it asks git whether the file is tracked and never changes the index.
    The human decides whether to untrack it.
    """
    try:
        done = subprocess.run(  # noqa: S603
            ["git", "-C", str(repo), "ls-files", "--error-unmatch", "--", _CANDIDATES_REL],  # noqa: S607
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return f"git rm --cached {_CANDIDATES_REL}"


def ensure_state_gitignore(state_dir: Path) -> Path:
    """Make ``<state_dir>/.gitignore`` ignore the machine-local files (ADR-0005).

    Missing patterns are appended; lines already in the file are kept. A second
    call changes nothing.
    """
    path = require_inside(state_dir, state_dir / ".gitignore")
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    present = {line.strip() for line in text.splitlines()}
    missing = [pattern for pattern in STATE_IGNORES if pattern not in present]
    if missing:
        separator = "\n" if text and not text.endswith("\n") else ""
        path.write_text(text + separator + "".join(f"{line}\n" for line in missing), "utf-8")
    return path


def knowledge_store(repo_path: Path, state_dir: Path, *, clock: Clock = utc_now) -> KnowledgeStore:
    """Return a project's knowledge sink: the git-tracked directory, indexed in its database."""
    return KnowledgeStore(repo_path / ".agentplane" / "knowledge", state_dir, clock=clock)


def modules_toml_text(resolved: ResolvedProject) -> str | None:
    """Return the project's ``modules.toml`` text, or ``None`` when it has no module map."""
    for base, path in (
        (resolved.repo_path, resolved.repo_path / ".agentplane" / "modules.toml"),
        (resolved.state_dir, resolved.state_dir / "modules.toml"),
    ):
        if path.is_file() and is_inside(base, path):
            return path.read_text(encoding="utf-8")
    return None
