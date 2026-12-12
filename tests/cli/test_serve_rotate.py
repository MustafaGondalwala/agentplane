"""``serve --rotate`` revokes the old token and sessions on a running daemon (ADR-0002 §9)."""

from __future__ import annotations

import http.client
import json
import socket
from collections.abc import Mapping
from pathlib import Path

import pytest

from agentplane.cli.compose import build_daemon
from agentplane.cli.project import load_user_config, read_bearer_token
from agentplane.cli.serve import main


def _call(
    port: int, method: str, path: str, *, headers: Mapping[str, str], body: str | None = None
) -> tuple[int, str, str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=dict(headers))
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8"), resp.headers.get("Set-Cookie") or ""
    finally:
        conn.close()


@pytest.mark.parametrize("extra", [[], ["--detach"]])
def test_rotate_revokes_the_running_daemons_token_sessions_and_pair_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: list[str]
) -> None:
    cfg = tmp_path / "config.toml"
    runtime = build_daemon(port=0, config_path=cfg, interval_s=60.0)
    runtime.start_background()
    try:
        port = runtime.port
        old = read_bearer_token(cfg)
        status, _body, cookie = _call(
            port, "POST", "/v1/auth/pair", headers={}, body=json.dumps({"code": runtime.pair_code})
        )
        assert status == 200
        session = {"Cookie": cookie.split(";")[0]}
        unused_code = runtime.auth.create_pair_code()

        assert main(["--rotate", "--port", str(port), "--config", str(cfg), *extra]) == 0
        assert "rotated" in capsys.readouterr().out
        new = read_bearer_token(cfg)
        assert new != old

        def health(headers: Mapping[str, str]) -> int:
            return _call(port, "GET", "/v1/health", headers=headers)[0]

        assert health(session) == 401
        assert health({"Authorization": f"Bearer {old}"}) == 401
        assert health({"Authorization": f"Bearer {new}"}) == 200
        body = json.dumps({"code": unused_code})
        assert _call(port, "POST", "/v1/auth/pair", headers={}, body=body)[0] == 401
    finally:
        runtime.stop()


def test_a_failed_bind_leaves_the_configured_port_alone(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    first = build_daemon(port=0, config_path=cfg, interval_s=60.0)
    first.stop()
    configured = load_user_config(cfg)["daemon"]["port"]
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        with pytest.raises(OSError):
            build_daemon(port=held.getsockname()[1], config_path=cfg, interval_s=60.0)
    assert load_user_config(cfg)["daemon"]["port"] == configured
