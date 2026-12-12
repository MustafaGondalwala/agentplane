"""The daemon must not do a reverse DNS lookup when it binds."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import cast

import pytest

from agentplane.api.auth import AuthManager
from agentplane.api.routes import ApiRouter
from agentplane.api.server import DaemonServer


def test_bind_skips_getfqdn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(name: str = "") -> str:
        raise AssertionError(f"socket.getfqdn({name!r}) called while binding")

    monkeypatch.setattr(socket, "getfqdn", fail)
    server = DaemonServer(
        port=0,
        auth=cast(AuthManager, object()),
        router=cast(ApiRouter, object()),
        web_dir=tmp_path,
    )
    server.stop()
