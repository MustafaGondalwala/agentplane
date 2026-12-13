"""Writers of the user config never lose each other's changes (tkt_e2f1b22b4b).

Each load, change and save runs under one lock: an in-process lock for threads and a
``flock`` on a sibling file for processes. The kernel drops ``flock`` when a process
dies, so a SIGKILLed writer cannot leave the config locked.
"""

from __future__ import annotations

import fcntl
import os
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agentplane.api.errors import ConfigUnreadableError
from agentplane.cli import project
from agentplane.cli.project import (
    UserConfigLockError,
    add_project,
    ensure_bearer_token,
    load_user_config,
    set_daemon_autostart,
)

_WRITERS = 8
_PER_WRITER = 10


def _config_files(directory: Path) -> list[str]:
    """Every file in the config directory except the lock file, which is expected."""
    return sorted(
        p.name for p in directory.iterdir() if p.is_file() and p.name != ".config.toml.lock"
    )


def _repo(base: Path, name: str) -> Path:
    repo = base / name
    (repo / ".agentplane").mkdir(parents=True)
    return repo


def test_threads_adding_projects_keep_every_project(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    jobs = [(w, i) for w in range(_WRITERS) for i in range(_PER_WRITER)]

    def add(job: tuple[int, int]) -> None:
        writer, index = job
        repo = _repo(tmp_path / "repos", f"r{writer}-{index}")
        add_project(repo, project_id=f"p{writer}-{index}", config_path=cfg)

    with ThreadPoolExecutor(max_workers=_WRITERS) as pool:
        for future in [pool.submit(add, job) for job in jobs]:
            future.result()

    projects = load_user_config(cfg)["projects"]
    assert len(projects) == _WRITERS * _PER_WRITER
    assert set(projects) == {f"p{w}-{i}" for w, i in jobs}
    assert stat.S_IMODE(cfg.stat().st_mode) == 0o600
    assert _config_files(tmp_path) == ["config.toml"]


def test_a_token_and_projects_written_together_are_both_kept(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    with ThreadPoolExecutor(max_workers=_WRITERS) as pool:
        futures = []
        for i in range(_PER_WRITER):
            repo = _repo(tmp_path / "repos", f"r{i}")
            futures.append(pool.submit(add_project, repo, project_id=f"p{i}", config_path=cfg))
            futures.append(pool.submit(ensure_bearer_token, cfg))
            futures.append(pool.submit(set_daemon_autostart, True, cfg))
        for future in futures:
            future.result()

    doc = load_user_config(cfg)
    assert len(doc["projects"]) == _PER_WRITER
    assert doc["daemon"]["autostart"] is True
    assert doc["daemon"]["bearer_token"] == ensure_bearer_token(cfg)


_CHILD_ADD = """
import sys
from pathlib import Path
from agentplane.cli.project import add_project
cfg, base, writer = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
for i in range({count}):
    add_project(base / f"r{{writer}}-{{i}}", project_id=f"p{{writer}}-{{i}}", config_path=cfg)
"""


def test_processes_adding_projects_keep_every_project(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    code = _CHILD_ADD.format(count=_PER_WRITER)
    children = [
        subprocess.Popen(  # noqa: S603 - the test's own interpreter, isolated with -P
            [sys.executable, "-P", "-c", code, str(cfg), str(tmp_path / "repos"), str(w)],
            stderr=subprocess.PIPE,
            text=True,
        )
        for w in range(4)
    ]
    for child in children:
        _, err = child.communicate(timeout=120)
        assert child.returncode == 0, err

    projects = load_user_config(cfg)["projects"]
    assert len(projects) == 4 * _PER_WRITER
    assert _config_files(tmp_path) == ["config.toml"]


_CHILD_HOLD = """
import sys, time
from pathlib import Path
from agentplane.cli.project import _user_config_lock
with _user_config_lock(Path(sys.argv[1])):
    print("locked", flush=True)
    time.sleep(120)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="flock is POSIX only")
def test_a_sigkilled_lock_holder_releases_the_lock(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    holder = subprocess.Popen(  # noqa: S603 - the test's own interpreter, isolated with -P
        [sys.executable, "-P", "-c", _CHILD_HOLD, str(cfg)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "locked"
        os.kill(holder.pid, 9)  # SIGKILL: no cleanup code runs in the holder
        holder.wait(timeout=10)
    finally:
        if holder.poll() is None:
            holder.kill()

    # Would raise UserConfigLockError if the dead holder still held the lock.
    set_daemon_autostart(True, cfg)
    assert load_user_config(cfg)["daemon"] == {"autostart": True}


@pytest.mark.skipif(sys.platform == "win32", reason="flock is POSIX only")
def test_a_config_held_by_another_process_is_refused_with_a_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "config.toml"
    monkeypatch.setattr(project, "_LOCK_TIMEOUT_SECONDS", 0.2)
    other = os.open(tmp_path / ".config.toml.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(other, fcntl.LOCK_EX)
    try:
        with pytest.raises(UserConfigLockError, match="locked by another agentplane process"):
            set_daemon_autostart(True, cfg)
    finally:
        fcntl.flock(other, fcntl.LOCK_UN)
        os.close(other)

    assert not cfg.exists()


def test_nested_locked_calls_do_not_wait_for_themselves(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    with project._user_config_lock(cfg):
        set_daemon_autostart(True, cfg)
        ensure_bearer_token(cfg)

    assert load_user_config(cfg)["daemon"]["autostart"] is True
    assert project._held_file_locks == {}


def test_failed_save_leaves_no_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "config.toml"
    set_daemon_autostart(False, cfg)
    before = cfg.read_bytes()

    def fail(self: Path, target: Path) -> Path:
        raise OSError("rename failed")

    monkeypatch.setattr(Path, "replace", fail)

    with pytest.raises(OSError, match="rename failed"):
        set_daemon_autostart(True, cfg)

    assert cfg.read_bytes() == before
    assert _config_files(tmp_path) == ["config.toml"]
    # The failed writer released the lock, so the next one is not refused.
    monkeypatch.undo()
    set_daemon_autostart(True, cfg)
    assert load_user_config(cfg)["daemon"]["autostart"] is True


def test_saved_config_is_owner_only_under_an_open_umask(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    previous = os.umask(0)
    try:
        set_daemon_autostart(True, cfg)
    finally:
        os.umask(previous)

    assert stat.S_IMODE(cfg.stat().st_mode) == 0o600


def _cannot_change_directories() -> bool:
    # Root ignores directory modes, so the unwritable-folder cases cannot be set up.
    return sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0)


@pytest.mark.skipif(_cannot_change_directories(), reason="needs a POSIX user who is not root")
def test_an_unwritable_folder_is_reported_as_config_blocked(tmp_path: Path) -> None:
    folder = tmp_path / "locked"
    folder.mkdir()
    cfg = folder / "config.toml"
    folder.chmod(0o500)
    try:
        with pytest.raises(ConfigUnreadableError) as err:
            set_daemon_autostart(True, cfg)
    finally:
        folder.chmod(0o700)
    assert err.value.code == "config_unreadable"
    assert "access is blocked" in err.value.message
    assert "Errno" not in err.value.message


@pytest.mark.skipif(_cannot_change_directories(), reason="needs a POSIX user who is not root")
def test_a_stored_token_is_read_without_the_lock_or_a_write(tmp_path: Path) -> None:
    folder = tmp_path / "sandboxed"
    folder.mkdir()
    cfg = folder / "config.toml"
    token = ensure_bearer_token(cfg)
    folder.chmod(0o500)
    try:
        assert ensure_bearer_token(cfg) == token
    finally:
        folder.chmod(0o700)
