"""Index sync and FTS keyword search (D3-D4)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from agentplane.cli.main import main
from agentplane.embeddings import StubEmbeddingProvider, get_provider
from agentplane.services.index import keyword_search, sync_index

TEMPLATE = Path(__file__).resolve().parents[1] / "fixtures" / "repos" / "mini_py"


def _mini_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "mini_py"
    shutil.copytree(TEMPLATE, repo, ignore=shutil.ignore_patterns("FIXTURE.md", ".git"))
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.local"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "f"], cwd=repo, check=True)
    return repo


def test_get_provider_stub_and_none() -> None:
    assert get_provider("stub").name == "stub"
    assert get_provider("none").dim == 0


def test_openai_compatible_requires_allow_remote() -> None:
    import pytest

    with pytest.raises(ValueError, match=r"index\.allow_remote"):
        get_provider(
            "openai-compatible",
            openai_base_url="https://api.openai.com/v1",
            allow_remote=False,
        )
    ok = get_provider(
        "openai-compatible",
        openai_base_url="https://api.openai.com/v1",
        allow_remote=True,
    )
    assert ok.name == "openai-compatible"


def test_index_reads_allow_remote_from_project_config(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    state.mkdir(parents=True, exist_ok=True)
    (state / "config.toml").write_text("[index]\nallow_remote = true\n", encoding="utf-8")
    # Remote host without --allow-remote must succeed via config.toml (N6).
    # We only construct the provider path; stub sync still uses stub.
    from agentplane.cli.main import _index_allow_remote

    assert _index_allow_remote(repo, None, flag=False) is True
    assert _index_allow_remote(tmp_path / "empty", None, flag=False) is False


def test_index_reads_allow_remote_from_plane_setting(tmp_path: Path) -> None:
    from agentplane.cli.main import _index_allow_remote
    from agentplane.cli.project import ResolvedProject
    from agentplane.storage.db import database_file, write_connection
    from agentplane.storage.repositories.settings import set_setting

    repo = _mini_repo(tmp_path)
    state = tmp_path / "plane-state"
    with write_connection(state) as conn:
        set_setting(conn, "index.allow_remote", "true", now="t0")
    resolved = ResolvedProject(
        id="p1",
        name="p1",
        repo_path=repo,
        state_dir=state,
        db_path=database_file(state),
        source="test",
    )
    assert _index_allow_remote(repo, resolved, flag=False) is True
    off = ResolvedProject(
        id="p2",
        name="p2",
        repo_path=repo,
        state_dir=tmp_path / "empty-state",
        db_path=tmp_path / "empty-state" / "plane.db",
        source="test",
    )
    assert _index_allow_remote(repo, off, flag=False) is False


def test_sync_index_stub_and_incremental(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    first = sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())
    assert first["embedded"] > 0
    assert first["reused"] == 0
    second = sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())
    assert second["embedded"] == 0
    assert second["reused"] == first["chunks_total"]
    # Edit one file → only that file's chunks re-embed
    util = repo / "src" / "mini_py" / "util.py"
    util.write_text(util.read_text(encoding="utf-8") + "\n# touch\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "edit"], cwd=repo, check=True)
    third = sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())
    assert third["embedded"] >= 1
    assert third["embedded"] < first["chunks_total"]


def test_keyword_search_with_none_provider(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    sync_index(repo, state_dir=state, provider=get_provider("none"))
    add_paths = {h["path"] for h in keyword_search(state, "add", limit=10)}
    assert "src/mini_py/util.py" in add_paths
    greet_paths = {h["path"] for h in keyword_search(state, "greeting", limit=10)}
    assert "src/mini_py/cli.py" in greet_paths


def test_cli_index_and_search(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    assert main(["--json", "index", str(repo), "--provider", "stub"], env={}, cwd=tmp_path) == 0
    assert (repo / ".agentplane" / "index.db").is_file()
    assert main(["--json", "search", "Greeter", str(repo)], env={}, cwd=tmp_path) == 0
