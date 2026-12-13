"""Concurrent writers of the user config must not share a temporary file."""

from __future__ import annotations

import os
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agentplane.cli.project import load_user_config, set_daemon_autostart

_WRITERS = 8


def test_concurrent_writers_all_succeed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "config.toml"
    # Hold every writer just before its rename, so all temporary files exist at once.
    barrier = threading.Barrier(_WRITERS, timeout=10)
    replace = Path.replace

    def replace_together(self: Path, target: Path) -> Path:
        barrier.wait()
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", replace_together)

    with ThreadPoolExecutor(max_workers=_WRITERS) as pool:
        futures = [pool.submit(set_daemon_autostart, True, cfg) for _ in range(_WRITERS)]
        for future in futures:
            future.result()

    assert load_user_config(cfg)["daemon"] == {"autostart": True}
    assert stat.S_IMODE(cfg.stat().st_mode) == 0o600
    assert list(tmp_path.iterdir()) == [cfg]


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
    assert list(tmp_path.iterdir()) == [cfg]


def test_saved_config_is_owner_only_under_an_open_umask(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    previous = os.umask(0)
    try:
        set_daemon_autostart(True, cfg)
    finally:
        os.umask(previous)

    assert stat.S_IMODE(cfg.stat().st_mode) == 0o600
