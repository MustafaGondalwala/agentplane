"""Tests for SSE event stream ``GET /v1/projects/{p}/events`` (docs/design/api.md §4)."""

from __future__ import annotations

import http.client
from datetime import UTC, datetime
from pathlib import Path

from agentplane.api.auth import AuthManager
from agentplane.api.routes import ApiRouter
from agentplane.api.server import DaemonServer
from agentplane.cli.project import add_project
from agentplane.services import bus
from agentplane.storage.db import write_connection

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def test_sse_stream_resume_and_gap_detection(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane") as conn:
        bus.publish(
            conn,
            channel="chat",
            from_agent="a",
            to_agent="all",
            kind="chat.note",
            summary="one",
            now=START.isoformat(),
        )
        bus.publish(
            conn,
            channel="chat",
            from_agent="a",
            to_agent="all",
            kind="chat.note",
            summary="two",
            now=START.isoformat(),
        )
        bus.publish(
            conn,
            channel="chat",
            from_agent="a",
            to_agent="all",
            kind="chat.note",
            summary="three",
            now=START.isoformat(),
        )
    add_project(repo, project_id="demo", config_path=cfg)

    srv = DaemonServer(
        port=0,
        auth=AuthManager("tok", clock=lambda: START),
        router=ApiRouter(config_path=cfg, clock=lambda: START),
    )
    srv.start_background()
    try:
        conn_http = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        conn_http.request(
            "GET",
            "/v1/projects/demo/events?since_seq=1",
            headers={"Authorization": "Bearer tok"},
        )
        resp = conn_http.getresponse()
        assert resp.status == 200
        assert "text/event-stream" in (resp.getheader("Content-Type") or "")
        body = resp.read().decode("utf-8")
        conn_http.close()
        assert "id: 2" in body
        assert "id: 3" in body
        assert "id: 1" not in body
        assert "event: gap" not in body

        # Simulate retention pruning seq 2 so seq 1 -> seq 3 has a gap
        with write_connection(repo / ".agentplane") as conn:
            conn.execute("DELETE FROM events WHERE seq = 2")

        conn_http2 = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        conn_http2.request(
            "GET",
            "/v1/projects/demo/events?since_seq=1",
            headers={"Authorization": "Bearer tok"},
        )
        resp2 = conn_http2.getresponse()
        body2 = resp2.read().decode("utf-8")
        conn_http2.close()
        assert "event: gap" in body2
        assert '"requested_since": 1' in body2
        assert '"first_seq": 3' in body2
    finally:
        srv.stop()
