"""The files of a task over REST: list, read and attach."""

from __future__ import annotations

import base64
import http.client
import json
from pathlib import Path
from typing import Any

from tests.task_text import FOR_YOU

from agentplane.api.auth import AuthManager
from agentplane.api.routes import ApiRouter
from agentplane.api.server import DaemonServer
from agentplane.cli.project import add_project
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection


def _project(tmp_path: Path) -> tuple[Path, Path, str]:
    cfg = tmp_path / "config.toml"
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    add_project(tmp_path / "demo", project_id="demo", config_path=cfg)
    with write_connection(state):
        pass
    task = WorkflowEngine(state).create_task("Ship it", "One change", for_you=FOR_YOU)
    return cfg, state, str(task["task_id"])


def test_a_file_bigger_than_the_usual_body_is_attached_listed_and_read(tmp_path: Path) -> None:
    cfg, state, tid = _project(tmp_path)
    server = DaemonServer(port=0, auth=AuthManager("tok"), router=ApiRouter(config_path=cfg))
    server.start_background()

    def call(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=30)
        connection.request(
            method,
            path,
            body=json.dumps(body) if body is not None else None,
            headers={"Authorization": "Bearer tok"},
        )
        answer = connection.getresponse()
        return answer.status, json.loads(answer.read())

    base = f"/v1/projects/demo/tasks/{tid}/files"
    big = base64.b64encode(b"x" * (4 * 1024 * 1024)).decode()
    try:
        status, _ = call("POST", base, {"author": "dev-1", "name": "a.pdf", "content_base64": big})
        assert status == 200
        status, listed = call("GET", base)
        assert [f["name"] for f in listed["files"]] == ["a.pdf"]
        status, read = call("GET", f"{base}/a.pdf")
        assert read["file"]["kind"] == "other"
        status, refused = call(
            "POST", base, {"author": "d", "name": "a.html", "content_base64": ""}
        )
        assert status == 409, refused
        assert call("GET", f"{base}/none.txt")[0] == 404
    finally:
        server.stop()
    assert (state / "artifacts" / tid / "a.pdf").is_file()
