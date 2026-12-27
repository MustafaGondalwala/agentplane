"""Index sync and FTS keyword search (D3-D4)."""

from __future__ import annotations

import io
import shutil
import subprocess
import urllib.error
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import main
from agentplane.embeddings import StubEmbeddingProvider, get_provider, providers
from agentplane.services.index import search, sync_index
from agentplane.storage import index_db
from agentplane.storage.index_db import IndexStore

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


def _fake_tags(monkeypatch: pytest.MonkeyPatch, body: bytes | None) -> None:
    """Answer Ollama's model list with ``body``; ``None`` means nothing is listening."""

    def fake_open(url: str, *, timeout_s: float) -> io.BytesIO:
        assert url == "http://127.0.0.1:11434/api/tags"
        if body is None:
            raise urllib.error.URLError("refused")
        return io.BytesIO(body)

    monkeypatch.setattr(providers, "_open", fake_open)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b'{"models": [{"name": "nomic-embed-text:latest"}]}', "ollama"),
        (b'{"models": [{"name": "llama3:latest"}]}', "none"),
        (b"[]", "none"),
        (None, "none"),
    ],
)
def test_auto_provider_needs_a_ready_ollama(
    monkeypatch: pytest.MonkeyPatch, body: bytes | None, expected: str
) -> None:
    _fake_tags(monkeypatch, body)
    assert get_provider("auto").name == expected


def test_index_without_provider_never_uses_the_stub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _mini_repo(tmp_path)
    _fake_tags(monkeypatch, None)
    assert main(["--json", "index", str(repo)], env={}, cwd=tmp_path) == 0
    assert '"none"' in capsys.readouterr().out


def test_openai_compatible_requires_allow_remote() -> None:
    with pytest.raises(ValueError, match=r"index\.allow_remote") as refused:
        get_provider(
            "openai-compatible",
            openai_base_url="https://api.openai.com/v1",
            allow_remote=False,
        )
    # The refusal names only the human's settings command, never a flag (ADR-0008).
    assert "agentplane settings set index.allow_remote true" in str(refused.value)
    assert "--allow-remote" not in str(refused.value)
    assert "N6" not in str(refused.value)
    ok = get_provider(
        "openai-compatible",
        openai_base_url="https://api.openai.com/v1",
        allow_remote=True,
    )
    assert ok.name == "openai-compatible"


def test_repository_config_cannot_grant_a_remote_host(tmp_path: Path) -> None:
    # ADR-0008: a repository file is written by the repository, so it may only narrow.
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    state.mkdir(parents=True, exist_ok=True)
    (state / "config.toml").write_text("[index]\nallow_remote = true\n", encoding="utf-8")
    from agentplane.cli.main import _index_allow_remote

    assert _index_allow_remote(repo, None, flag=None) is False
    assert _index_allow_remote(tmp_path / "empty", None, flag=None) is False
    with pytest.raises(ValueError, match=r"needs the human.*settings set index\.allow_remote true"):
        _index_allow_remote(repo, None, flag=True)


def test_flag_and_repository_config_narrow_a_granted_remote_host(tmp_path: Path) -> None:
    from agentplane.cli.main import _index_allow_remote
    from agentplane.cli.project import ResolvedProject
    from agentplane.storage.db import database_file, write_connection
    from agentplane.storage.repositories.settings import set_setting

    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    state.mkdir(parents=True, exist_ok=True)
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
    assert _index_allow_remote(repo, resolved, flag=None) is True
    assert _index_allow_remote(repo, resolved, flag=True) is True
    # --no-allow-remote narrows for one run.
    assert _index_allow_remote(repo, resolved, flag=False) is False
    # allow_remote = false in the repository narrows for that repository.
    (state / "config.toml").write_text("[index]\nallow_remote = false\n", encoding="utf-8")
    assert _index_allow_remote(repo, resolved, flag=None) is False
    assert _index_allow_remote(repo, resolved, flag=True) is False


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
    assert _index_allow_remote(repo, resolved, flag=None) is True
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


class _Recording(StubEmbeddingProvider):
    """Stub that remembers every text it was asked to embed."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        self.texts.extend(texts)
        return super().embed(texts)


def _rows(state: Path) -> list[dict[str, Any]]:
    with IndexStore(state) as store:
        return store.all_chunks()


def test_switching_provider_embeds_again(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    first = sync_index(repo, state_dir=state, provider=get_provider("none"))
    second = sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())
    assert second["embedded"] == first["chunks_total"]
    assert second["reused"] == 0
    assert all(row["dim"] == StubEmbeddingProvider().dim for row in _rows(state))


def test_none_provider_keeps_stored_vectors(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    first = sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())
    sync_index(repo, state_dir=state, provider=get_provider("none"))
    assert all(row["dim"] == StubEmbeddingProvider().dim for row in _rows(state))
    back = sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())
    assert back["embedded"] == 0
    assert back["reused"] == first["chunks_total"]


def test_added_line_embeds_only_the_changed_chunk(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())
    util = repo / "src" / "mini_py" / "util.py"
    before = next(row for row in _rows(state) if row["symbol"] == "add")
    util.write_text("# one more line\n" + util.read_text(encoding="utf-8"), encoding="utf-8")

    provider = _Recording()
    result = sync_index(repo, state_dir=state, provider=provider)

    assert result["embedded"] == 1
    assert "# one more line" in provider.texts[0]
    after = next(row for row in _rows(state) if row["symbol"] == "add")
    assert after["chunk_id"] == before["chunk_id"]
    assert after["start_line"] == before["start_line"] + 1


def test_force_also_deletes_removed_chunks(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())
    (repo / "src" / "mini_py" / "util.py").unlink()
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)

    result = sync_index(repo, state_dir=state, provider=StubEmbeddingProvider(), force=True)

    assert result["deleted"] >= 1
    assert not [row for row in _rows(state) if row["path"].endswith("mini_py/util.py")]


def test_keyword_search_with_none_provider(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    sync_index(repo, state_dir=state, provider=get_provider("none"))
    add_paths = {h.path for h in search(state, "add", limit=10)}
    assert "src/mini_py/util.py" in add_paths
    greet_paths = {h.path for h in search(state, "greeting", limit=10)}
    assert "src/mini_py/cli.py" in greet_paths


def test_cli_index_and_search(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    assert main(["--json", "index", str(repo), "--provider", "stub"], env={}, cwd=tmp_path) == 0
    assert (repo / ".agentplane" / "index.db").is_file()
    assert main(["--json", "search", "Greeter", str(repo)], env={}, cwd=tmp_path) == 0


def test_keyword_search_without_fts5(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(index_db, "_has_fts5", lambda conn: False)
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    sync_index(repo, state_dir=state, provider=get_provider("none"))

    hits = search(state, "add integers", limit=10)

    assert hits[0].symbol == "add"
    assert hits[0].score > 0
    assert search(state, "integers zebra", limit=10)[0].symbol == "add"
    assert search(state, "zebra", limit=10) == []
    assert search(state, "::", limit=10) == []

    (repo / "src" / "mini_py" / "util.py").unlink()
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    sync_index(repo, state_dir=state, provider=get_provider("none"))
    assert search(state, "integers", limit=10) == []


def test_changed_keyword_backend_rebuilds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    sync_index(repo, state_dir=state, provider=get_provider("none"))
    monkeypatch.setattr(index_db, "_has_fts5", lambda conn: False)

    second = sync_index(repo, state_dir=state, provider=get_provider("none"))

    assert second["embedded"] == 0
    assert search(state, "add integers", limit=10)


def test_keyword_only_index_reports_no_embedded_chunks(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    report = sync_index(repo, state_dir=repo / ".agentplane", provider=get_provider("none"))
    assert report["chunks_total"] > 0
    assert report["embedded"] == 0


def _keyword_writes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every statement any later index run sends that writes a keyword row."""
    written: list[str] = []
    opened = IndexStore.__init__
    starts = tuple(
        f"{verb} {table}"
        for verb in ("INSERT INTO", "UPDATE", "DELETE FROM")
        for table in ("chunks_fts", "chunk_terms")
    )

    def watched(store: IndexStore, state_dir: Path) -> None:
        opened(store, state_dir)
        store._conn.set_trace_callback(
            lambda sql: written.append(sql) if sql.lstrip().startswith(starts) else None
        )

    monkeypatch.setattr(IndexStore, "__init__", watched)
    return written


@pytest.mark.parametrize("fts5", [True, False])
def test_an_unchanged_second_sync_writes_no_keyword_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fts5: bool
) -> None:
    if not fts5:
        monkeypatch.setattr(index_db, "_has_fts5", lambda conn: False)
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    written = _keyword_writes(monkeypatch)
    sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())
    assert written
    written.clear()

    sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())
    sync_index(repo, state_dir=state, provider=StubEmbeddingProvider(), force=True)

    assert written == []
    assert search(state, "greeting", limit=10)


def test_a_relabelled_chunk_is_found_by_its_new_module(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    state.mkdir()
    modules = state / "modules.toml"
    modules.write_text('[modules.walrus]\npaths = ["src"]\n', encoding="utf-8")
    sync_index(repo, state_dir=state, provider=get_provider("none"))
    before = {hit.path for hit in search(state, "walrus", limit=50)}
    assert "src/mini_py/util.py" in before

    modules.write_text('[modules.narwhal]\npaths = ["src"]\n', encoding="utf-8")
    sync_index(repo, state_dir=state, provider=get_provider("none"))

    assert {hit.path for hit in search(state, "narwhal", limit=50)} == before
    assert search(state, "walrus", limit=50) == []

    # A new model embeds every chunk again, which must relabel the keyword rows too.
    modules.write_text('[modules.walrus]\npaths = ["src"]\n', encoding="utf-8")
    sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())

    assert {hit.path for hit in search(state, "walrus", limit=50)} == before
    assert search(state, "narwhal", limit=50) == []


@pytest.mark.parametrize("fts5", [True, False])
def test_stale_chunks_are_deleted_in_batches_with_their_keywords(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fts5: bool
) -> None:
    if not fts5:
        monkeypatch.setattr(index_db, "_has_fts5", lambda conn: False)
    monkeypatch.setattr(index_db, "_DELETE_BATCH", 2)
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    first = sync_index(repo, state_dir=state, provider=get_provider("none"))
    shutil.rmtree(repo / "src")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)

    result = sync_index(repo, state_dir=state, provider=get_provider("none"))

    assert result["deleted"] > 2
    assert result["chunks_total"] == first["chunks_total"] - result["deleted"]
    table = "chunks_fts" if fts5 else "chunk_terms"
    with IndexStore(state) as store:
        kept = {row["chunk_id"] for row in store.all_chunks()}
        keyed = {row[0] for row in store._conn.execute(f"SELECT chunk_id FROM {table}")}  # noqa: S608
    assert keyed == kept


def test_progress_is_told_after_each_batch(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    told: list[tuple[int, int]] = []

    result = sync_index(
        repo,
        state_dir=repo / ".agentplane",
        provider=StubEmbeddingProvider(),
        batch_size=2,
        progress=lambda done, total: told.append((done, total)),
    )

    total = result["chunks_total"]
    assert told == [(min(done + 2, total), total) for done in range(0, total, 2)]
