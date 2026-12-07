"""Tests for cli/compose.py and cli/serve.py."""

from __future__ import annotations

import http.client
import json
from pathlib import Path

from agentplane.cli.compose import build_daemon
from agentplane.cli.project import read_bearer_token
from agentplane.cli.serve import build_parser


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


def test_serve_parser_defaults() -> None:
    args = build_parser().parse_args([])
    assert args.port == 8766
    assert args.rotate is False
    assert args.interval == 15.0
    assert args.config is None
