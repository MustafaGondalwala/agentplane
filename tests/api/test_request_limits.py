"""Request bodies are capped and a silent client is dropped."""

from __future__ import annotations

import socket
from collections.abc import Iterator

import pytest

from agentplane.api import server
from agentplane.api.auth import AuthManager
from agentplane.api.routes import ApiRouter


@pytest.fixture
def daemon() -> Iterator[server.DaemonServer]:
    running = server.DaemonServer(port=0, auth=AuthManager("tok"), router=ApiRouter())
    running.start_background()
    try:
        yield running
    finally:
        running.stop()


def _answer(port: int, path: str, length: int, *, auth: str = "") -> bytes:
    """Send headers that announce ``length`` bytes, send none, and read the reply."""
    head = f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {length}\r\n{auth}\r\n"
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(head.encode("ascii"))
        return b"".join(iter(lambda: sock.recv(4096), b""))


@pytest.mark.parametrize(
    ("path", "length", "auth"),
    [
        ("/v1/auth/pair", 4 * 1024 + 1, ""),
        ("/mcp/demo", 4 * 1024 * 1024 + 1, "Authorization: Bearer tok\r\n"),
    ],
)
def test_an_oversized_body_is_refused_before_it_is_read(
    daemon: server.DaemonServer, monkeypatch: pytest.MonkeyPatch, path: str, length: int, auth: str
) -> None:
    monkeypatch.setattr(server.ApiRouter, "resolve_project_for_route", _Resolved)

    reply = _answer(daemon.port, path, length, auth=auth)

    assert b" 403 " in reply.split(b"\r\n")[0]
    assert b"request body is too large" in reply


def test_a_body_that_never_arrives_is_refused(
    daemon: server.DaemonServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server._RequestHandler, "timeout", 0.2)

    assert b"did not arrive in time" in _answer(daemon.port, "/v1/auth/pair", 10)


class _Resolved:
    def __init__(self, *_args: object) -> None:
        pass

    def to_meta(self) -> dict[str, str]:
        return {"id": "demo"}
