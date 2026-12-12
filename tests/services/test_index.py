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
    hits = keyword_search(state, "add greeting", limit=10)
    assert hits
    paths = {h["path"] for h in hits}
    assert any("util.py" in p or "cli.py" in p for p in paths)


def test_cli_index_and_search(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    assert main(["--json", "index", str(repo), "--provider", "stub"], env={}, cwd=tmp_path) == 0
    assert (repo / ".agentplane" / "index.db").is_file()
    assert main(["--json", "search", "Greeter", str(repo)], env={}, cwd=tmp_path) == 0
