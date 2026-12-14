"""``plane_search``: the repository index over MCP (tkt_74f2daaf32)."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.project import add_project
from agentplane.embeddings import host, providers
from agentplane.mcp import http as mcp_http
from agentplane.services.index import sync_index
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo

START = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
TEMPLATE = Path(__file__).resolve().parents[1] / "fixtures" / "repos" / "mini_py"


class _Model:
    """Fake Ollama: everything points the same way, so every chunk is a vector hit."""

    name = "ollama"
    dim = 2

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        if self.fail:
            raise RuntimeError("model gone")
        return [(1.0, 0.0) for _ in texts]


class _Project:
    def __init__(self, tmp_path: Path) -> None:
        self.repo = tmp_path / "mini_py"
        shutil.copytree(TEMPLATE, self.repo, ignore=shutil.ignore_patterns("FIXTURE.md", ".git"))
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)  # noqa: S607
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)  # noqa: S607
        self.config = tmp_path / "cfg" / "config.toml"
        with write_connection(self.repo / ".agentplane") as conn:
            agents_repo.upsert_agent(
                conn,
                agent_id="dev",
                role="coding",
                tier="worker",
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=START.isoformat(),
            )
        add_project(self.repo, project_id="demo", name="Demo", config_path=self.config)
        self.handler = mcp_http.McpHttpHandler(config_path=self.config, clock=lambda: START)

    def call(self, **arguments: Any) -> dict[str, Any]:
        """The JSON-RPC answer to one ``plane_search`` call."""
        _, body = self.handler.handle_http(
            "demo",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "plane_search", "arguments": arguments},
            },
            agent_id="dev",
        )
        assert body is not None
        return body

    def search(self, **arguments: Any) -> dict[str, Any]:
        result = json.loads(self.call(**arguments)["result"]["content"][0]["text"])["result"]
        assert isinstance(result, dict)
        return result


def test_keyword_search_needs_no_model(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    sync_index(project.repo, provider=providers.get_provider("none"))

    found = project.search(query="hello")

    assert found["indexed"] is True
    assert found["provider"] == "none"
    assert found["hits"]
    assert {hit["source"] for hit in found["hits"]} == {"keyword"}
    assert set(found["hits"][0]) == {
        "path",
        "start_line",
        "end_line",
        "symbol",
        "module",
        "score",
        "source",
    }
    assert "note" not in found


def test_a_missing_index_is_said_and_not_created(tmp_path: Path) -> None:
    project = _Project(tmp_path)

    found = project.search(query="hello")

    assert found["indexed"] is False
    assert found["hits"] == []
    assert "agentplane index" in found["note"]
    assert not (project.repo / ".agentplane" / "index.db").exists()


def test_no_match_says_what_to_try(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    sync_index(project.repo, provider=providers.get_provider("none"))

    found = project.search(query="zzzznothing")

    assert found["indexed"] is True
    assert found["hits"] == []
    assert "words the code uses" in found["note"]


@pytest.mark.parametrize(
    ("limit", "count"), [(1, 1), (0, 1), (None, None), ("2", None), (True, None)]
)
def test_limit_is_clamped_and_defaults(tmp_path: Path, limit: object, count: int | None) -> None:
    project = _Project(tmp_path)
    sync_index(project.repo, provider=providers.get_provider("stub"))
    everything = len(project.search(query="hello", limit=50)["hits"])
    assert everything > 1

    found = project.search(query="hello", limit=limit)

    assert len(found["hits"]) == (count or min(everything, 10))


def test_stub_vectors_are_used_and_a_module_is_accepted(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    sync_index(project.repo, provider=providers.get_provider("stub"))

    found = project.search(query="hello", module="nope")

    assert found["provider"] == "stub"
    assert any(hit["source"] in ("vector", "both") for hit in found["hits"])


@pytest.mark.parametrize(
    ("ready", "busy", "fail", "provider", "vectors"),
    [
        (True, False, False, "ollama", True),
        (False, False, False, "none", False),
        (True, True, False, "none", False),
        (True, False, True, "ollama", False),
    ],
)
def test_the_model_is_used_only_when_it_is_ready_and_free(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ready: bool,
    busy: bool,
    fail: bool,
    provider: str,
    vectors: bool,
) -> None:
    project = _Project(tmp_path)
    sync_index(project.repo, provider=_Model())
    monkeypatch.setattr(providers, "ollama_ready", lambda: ready)
    monkeypatch.setattr(providers, "get_provider", lambda name, **_: _Model(fail=fail))
    holder = (project.config.parent if busy else tmp_path / "elsewhere") / host.LOCK_NAME

    with host.model_slot(holder):
        found = project.search(query="hello")

    assert found["provider"] == provider
    assert found["hits"]
    assert any(hit["source"] in ("vector", "both") for hit in found["hits"]) is vectors


def test_an_empty_query_is_an_error(tmp_path: Path) -> None:
    body = _Project(tmp_path).call(query="  ")

    assert "requires query" in body["error"]["message"]


def test_an_unreadable_index_is_an_error_that_names_the_fix(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    (project.repo / ".agentplane" / "index.db").write_bytes(b"not a database" * 100)

    body = project.call(query="hello")

    assert "agentplane index" in body["error"]["message"]
