"""``uninstall`` does not trust the paths in a repository's ``client.json``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentplane.runtimes.client_config import CLIENT_MANIFEST, uninstall_client

_MCP = json.dumps({"mcpServers": {"agentplane": {"type": "http"}}})


def _repo(tmp_path: Path, *paths: str) -> Path:
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    files = [{"path": path, "kind": "mcp", "created": True} for path in paths]
    (repo / ".agentplane" / CLIENT_MANIFEST).write_text(
        json.dumps({"files": files}), encoding="utf-8"
    )
    return repo


@pytest.mark.parametrize("form", ["absolute", "traversal"])
def test_a_manifest_path_outside_the_repository_is_skipped(tmp_path: Path, form: str) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text(_MCP, encoding="utf-8")
    listed = str(outside) if form == "absolute" else "../outside.json"
    repo = _repo(tmp_path, listed)

    outcome = uninstall_client(repo, repo / ".agentplane")

    assert outside.read_text(encoding="utf-8") == _MCP
    assert (outcome["skipped"], outcome["removed"], outcome["edited"]) == ([listed], [], [])


def test_a_name_init_does_not_write_is_skipped(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "package.json")
    (repo / "package.json").write_text(_MCP, encoding="utf-8")

    assert uninstall_client(repo, repo / ".agentplane")["skipped"] == ["package.json"]
    assert (repo / "package.json").read_text(encoding="utf-8") == _MCP


@pytest.mark.parametrize("manifest", [True, False])
def test_a_known_name_that_links_outside_the_repository_is_skipped(
    tmp_path: Path, manifest: bool
) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text(_MCP, encoding="utf-8")
    repo = _repo(tmp_path, ".mcp.json")
    if not manifest:
        (repo / ".agentplane" / CLIENT_MANIFEST).unlink()
    (repo / ".mcp.json").symlink_to(outside)

    outcome = uninstall_client(repo, repo / ".agentplane")

    assert outcome["skipped"] == [".mcp.json"]
    assert (repo / ".mcp.json").is_symlink()
    assert outside.read_text(encoding="utf-8") == _MCP
