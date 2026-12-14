"""Hybrid search: rank fusion, module boost and keyword fallback (D5, ADR-0006 §5)."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from agentplane.cli import main as cli
from agentplane.embeddings import get_provider, host, providers
from agentplane.services import index as index_service
from agentplane.services.index import reciprocal_rank_fusion, search, sync_index
from agentplane.storage import index_db
from agentplane.storage.index_db import IndexStore

TEMPLATE = Path(__file__).resolve().parents[1] / "fixtures" / "repos" / "mini_py"


class _Meaning:
    """Fake model: texts about saying hello and the word "salutation" point the same way."""

    name = "ollama"
    dim = 2

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("model gone")
        return [(3.0, 0.0) if "hello" in t or "salutation" in t else (0.0, 3.0) for t in texts]


def _mini_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "mini_py"
    shutil.copytree(TEMPLATE, repo, ignore=shutil.ignore_patterns("FIXTURE.md", ".git"))
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    return repo


def test_fusion_ranks_shared_ids_first_and_names_the_source() -> None:
    fused = reciprocal_rank_fusion(["a", "b"], ["c", "b"])

    assert [(item, source) for item, _, source in fused] == [
        ("b", "both"),
        ("a", "keyword"),
        ("c", "vector"),
    ]


def test_fusion_boosts_the_module() -> None:
    fused = reciprocal_rank_fusion(["a", "b"], [], boosted={"b"})

    assert [item for item, _, _ in fused] == ["b", "a"]


def test_vectors_find_what_keywords_miss(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    sync_index(repo, provider=_Meaning())
    state = repo / ".agentplane"

    assert search(state, "salutation") == []
    hits = search(state, "salutation", provider=_Meaning(), limit=3)

    assert hits[0].source == "vector"
    assert hits[0].path == "src/mini_py/cli.py"


def test_module_boost_reorders_hits(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    (repo / ".agentplane").mkdir()
    (repo / ".agentplane" / "modules.toml").write_text(
        '[modules.tests]\npaths = ["tests/**"]\n[modules.src]\npaths = ["src/**"]\n',
        encoding="utf-8",
    )
    sync_index(repo, provider=_Meaning())
    state = repo / ".agentplane"

    for module in ("tests", "src"):
        assert search(state, "add", module=module)[0].module == module


@pytest.mark.parametrize("provider", [None, _Meaning(fail=True)])
def test_keywords_only_without_a_usable_model(tmp_path: Path, provider: _Meaning | None) -> None:
    repo = _mini_repo(tmp_path)
    sync_index(repo, provider=_Meaning())

    hits = search(repo / ".agentplane", "add integers", provider=provider)

    assert hits
    assert {h.source for h in hits} == {"keyword"}


def test_model_is_not_called_for_an_index_without_its_vectors(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    sync_index(repo, provider=get_provider("none"))
    provider = _Meaning()

    assert search(repo / ".agentplane", "add", provider=provider)
    assert provider.calls == 0
    assert search(repo / ".agentplane", "  ", provider=provider) == []


def test_large_index_compares_only_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _mini_repo(tmp_path)
    sync_index(repo, provider=_Meaning())
    monkeypatch.setattr(index_service, "_FULL_SCAN_LIMIT", 1)

    assert search(repo / ".agentplane", "salutation", provider=_Meaning()) == []


def test_older_vectors_are_scaled_to_unit_length(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    state = repo / ".agentplane"
    sync_index(repo, provider=_Meaning())
    with IndexStore(state) as store:
        store._conn.execute("UPDATE chunks SET embedding = ?", (index_db.floats_to_blob((3, 4)),))
        store._conn.execute("DELETE FROM meta WHERE key = 'vectors'")
        store.commit()

    with IndexStore(state) as store:
        vectors = [row["embedding"] for row in store.all_chunks()]

    assert vectors[0] == pytest.approx([0.6, 0.8])


@pytest.mark.parametrize(("busy", "source"), [(False, "vector"), (True, None)])
def test_cli_search_takes_the_model_slot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    busy: bool,
    source: str | None,
) -> None:
    repo = _mini_repo(tmp_path)
    sync_index(repo, provider=_Meaning())
    monkeypatch.setattr(providers, "ollama_ready", lambda: True)
    monkeypatch.setattr(providers, "get_provider", lambda name, **_: _Meaning())
    cfg = tmp_path / "cfg" / "config.toml"
    argv = ["--config", str(cfg), "--json", "search", "salutation", str(repo), "--module", "x"]

    holder = tmp_path / ("cfg" if busy else "elsewhere") / host.LOCK_NAME
    with host.model_slot(holder):
        assert cli.main(argv, env={}, cwd=tmp_path) == 0

    hits = json.loads(capsys.readouterr().out)["result"]["hits"]
    assert (hits[0]["source"] if hits else None) == source


def test_query_provider_follows_the_index(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(providers, "ollama_ready", lambda: False)
    options = {"allow_remote": False, "openai_base_url": "", "openai_api_key": ""}

    assert providers.query_provider({"ollama"}, **options) is None
    assert providers.query_provider({"none"}, **options) is None
    stub = providers.query_provider({"stub"}, **options)
    assert stub is not None and stub.name == "stub"
    options["openai_base_url"] = "http://127.0.0.1:9/v1"
    remote = providers.query_provider({"openai-compatible"}, **options)
    assert remote is not None and remote.name == "openai-compatible"
