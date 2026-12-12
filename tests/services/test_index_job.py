"""Throttled background indexing: batches, pause, model lock (D4, ADR-0006 §4)."""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from agentplane.cli.main import main
from agentplane.embeddings import (
    NoneEmbeddingProvider,
    StubEmbeddingProvider,
    get_provider,
    host,
)
from agentplane.scheduler import indexing
from agentplane.scheduler.loop import DaemonScheduler
from agentplane.services.index import (
    keyword_search,
    stored_providers,
    sync_index,
    wanted_provider,
)

TEMPLATE = Path(__file__).resolve().parents[1] / "fixtures" / "repos" / "mini_py"


class _FakeOllama(StubEmbeddingProvider):
    """Stub vectors under the ollama name; records batch sizes."""

    def __init__(self) -> None:
        self.batches: list[int] = []

    @property
    def name(self) -> str:
        return "ollama"

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        self.batches.append(len(texts))
        return super().embed(texts)


def _mini_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "mini_py"
    shutil.copytree(TEMPLATE, repo, ignore=shutil.ignore_patterns("FIXTURE.md", ".git"))
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    return repo


def _fake_ollama(monkeypatch: pytest.MonkeyPatch, *modules: str) -> _FakeOllama:
    fake = _FakeOllama()
    for module in modules:
        monkeypatch.setattr(f"{module}.get_provider", lambda name, **_: fake)
    # The job asks for ``none`` too; only the model name may hand out the fake.
    monkeypatch.setattr(
        indexing, "get_provider", lambda name: fake if name == "ollama" else get_provider(name)
    )
    monkeypatch.setattr(indexing, "ollama_ready", lambda: True)
    return fake


def test_sync_embeds_in_batches(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    provider = _FakeOllama()

    result = sync_index(repo, provider=provider, batch_size=2)

    assert max(provider.batches) == 2
    assert sum(provider.batches) == result["embedded"] == result["chunks_total"]
    assert result["paused"] is False


def test_pause_keeps_the_rest_searchable_and_resumes(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    answers = iter([False, True])

    first = sync_index(
        repo, provider=_FakeOllama(), batch_size=2, should_pause=lambda: next(answers)
    )

    assert first["paused"] is True
    assert first["embedded"] == 2
    assert first["pending"] == first["chunks_total"] - 2
    assert keyword_search(repo / ".agentplane", "integers")
    second = sync_index(repo, provider=_FakeOllama())
    assert second["embedded"] == first["pending"]


def test_model_slot_allows_one_holder(tmp_path: Path) -> None:
    lock = tmp_path / "cfg" / host.LOCK_NAME
    with host.model_slot(lock) as first, host.model_slot(lock) as second:
        assert (first, second) == (True, False)
    with host.model_slot(lock) as again:
        assert again


def test_cli_index_refuses_while_the_lock_is_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _mini_repo(tmp_path)
    fake = _fake_ollama(monkeypatch, "agentplane.cli.main")
    cfg = tmp_path / "cfg" / "config.toml"
    argv = ["--config", str(cfg), "--json", "index", str(repo), "--provider", "ollama"]

    with host.model_slot(cfg.parent / host.LOCK_NAME):
        assert main(argv, env={}, cwd=tmp_path) == 1
    captured = capsys.readouterr()
    assert "another local model job" in captured.out + captured.err
    assert fake.batches == []

    monkeypatch.setattr("agentplane.cli.main.memory_pressure", lambda: False)
    assert main(argv, env={}, cwd=tmp_path) == 0
    assert fake.batches


def test_job_refreshes_only_an_existing_changed_index(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    now = [0.0]
    job = indexing.IndexJob(
        lock_path=tmp_path / host.LOCK_NAME, clock=lambda: now[0], pressure=lambda: False
    )
    job.refresh(repo)
    job.wait()
    assert not (repo / ".agentplane" / "index.db").exists()

    sync_index(repo, provider=StubEmbeddingProvider())
    first = job.run(repo)
    assert first is not None
    assert job.run(repo) is None
    (repo / "src" / "mini_py" / "util.py").write_text("def zebra() -> None: ...\n")
    job.refresh(repo)
    job.wait(timeout=30)
    assert keyword_search(repo / ".agentplane", "zebra")

    (repo / "src" / "mini_py" / "util.py").write_text("def walrus() -> None: ...\n")
    job.refresh(repo)
    job.wait(timeout=30)
    assert not keyword_search(repo / ".agentplane", "walrus")
    now[0] = 301.0
    job.refresh(repo)
    job.wait(timeout=30)
    assert keyword_search(repo / ".agentplane", "walrus")


def test_job_loads_a_model_only_for_an_index_that_has_its_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    sync_index(repo, provider=_FakeOllama())
    fake = _fake_ollama(monkeypatch)
    lock = tmp_path / host.LOCK_NAME
    job = indexing.IndexJob(lock_path=lock, pressure=lambda: False)
    (repo / "src" / "mini_py" / "util.py").write_text("def zebra() -> None: ...\n")

    with host.model_slot(lock):
        assert job.run(repo) is None
    assert fake.batches == []
    assert job.run(repo) is not None
    assert fake.batches
    assert stored_providers(state) == {"ollama"}


def _vectors(repo: Path) -> dict[str, bytes]:
    with sqlite3.connect(repo / ".agentplane" / "index.db") as conn:
        return dict(conn.execute("SELECT chunk_id, embedding FROM chunks").fetchall())


@pytest.mark.parametrize("provider", [_FakeOllama(), NoneEmbeddingProvider()], ids=lambda p: p.name)
def test_forced_run_that_embeds_nothing_keeps_the_vectors(
    tmp_path: Path, provider: StubEmbeddingProvider
) -> None:
    repo = _mini_repo(tmp_path)
    sync_index(repo, provider=_FakeOllama())
    before = _vectors(repo)

    sync_index(repo, provider=provider, force=True, should_pause=lambda: True)

    assert _vectors(repo) == before
    assert all(before.values())
    assert stored_providers(repo / ".agentplane") == {"ollama"}


def test_job_finishes_a_paused_first_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _mini_repo(tmp_path)
    sync_index(repo, provider=_FakeOllama(), should_pause=lambda: True)
    fake = _fake_ollama(monkeypatch)
    job = indexing.IndexJob(lock_path=tmp_path / host.LOCK_NAME, pressure=lambda: False)

    assert job.run(repo) is not None

    assert fake.batches
    assert stored_providers(repo / ".agentplane") == {"ollama"}
    assert job.run(repo) is None


def test_job_finishes_a_pause_made_after_its_last_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _mini_repo(tmp_path)
    sync_index(repo, provider=StubEmbeddingProvider())
    fake = _fake_ollama(monkeypatch)
    job = indexing.IndexJob(lock_path=tmp_path / host.LOCK_NAME, pressure=lambda: False)
    assert job.run(repo) is not None
    # A paused switch to the model leaves the tracked files as the job last saw them.
    sync_index(repo, provider=_FakeOllama(), should_pause=lambda: True)

    assert job.run(repo) is not None

    assert fake.batches
    assert stored_providers(repo / ".agentplane") == {"ollama"}


def test_job_embeds_what_changed_while_ollama_was_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _mini_repo(tmp_path)
    sync_index(repo, provider=_FakeOllama())
    fake = _fake_ollama(monkeypatch)
    ready = [False]
    monkeypatch.setattr(indexing, "ollama_ready", lambda: ready[0])
    job = indexing.IndexJob(lock_path=tmp_path / host.LOCK_NAME, pressure=lambda: False)
    (repo / "src" / "mini_py" / "util.py").write_text("def zebra() -> None: ...\n")

    assert job.run(repo) is not None
    assert "none" in stored_providers(repo / ".agentplane")
    assert job.run(repo) is None
    ready[0] = True
    assert job.run(repo) is not None

    assert fake.batches == [1]
    assert stored_providers(repo / ".agentplane") == {"ollama"}


def test_index_without_a_record_counts_its_ollama_vectors(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    sync_index(repo, provider=_FakeOllama())
    with sqlite3.connect(state / "index.db") as conn:
        conn.execute("DELETE FROM meta WHERE key = 'wanted'")

    assert wanted_provider(state) == "ollama"


def test_job_skips_under_pressure_and_logs_failures(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    lock = tmp_path / host.LOCK_NAME
    assert indexing.IndexJob(lock_path=lock, pressure=lambda: True).run(tmp_path) is None
    job = indexing.IndexJob(lock_path=lock, pressure=lambda: False)
    assert job.run(tmp_path) is None
    assert "background index" in caplog.text


@pytest.mark.parametrize(
    ("platform", "output", "expected"),
    [
        ("darwin", "1\n", False),
        ("darwin", "4\n", True),
        ("darwin", "nonsense", False),
        ("linux", "MemTotal: 1000 kB\nMemAvailable: 50 kB\n", True),
        ("linux", "MemTotal: 1000 kB\nMemAvailable: 500 kB\n", False),
    ],
)
def test_memory_pressure(
    monkeypatch: pytest.MonkeyPatch, platform: str, output: str, expected: bool
) -> None:
    monkeypatch.setattr(host.sys, "platform", platform)
    monkeypatch.setattr(
        host.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=output)
    )
    monkeypatch.setattr(host.Path, "read_text", lambda self, **k: output)
    assert host.memory_pressure() is expected


def test_scheduler_tick_refreshes_each_project(tmp_path: Path) -> None:
    from agentplane.cli.project import add_project
    from agentplane.storage.db import write_connection

    repo = _mini_repo(tmp_path)
    cfg = tmp_path / "config.toml"
    record = add_project(str(repo), config_path=cfg)
    with write_connection(record.state_dir):
        pass
    seen: list[Path] = []

    DaemonScheduler(config_path=cfg, index_refresh=seen.append).tick_once()

    assert seen == [record.repo_path]
