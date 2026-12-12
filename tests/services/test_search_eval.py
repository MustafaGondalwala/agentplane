"""recall@10 over the fixture query set (D6, ADR-0006 §6)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from agentplane.cli.main import main
from agentplane.embeddings import StubEmbeddingProvider, get_provider, host
from agentplane.services.search_eval import Query, evaluate, load_queries

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "repos" / "search_eval"
REPO = FIXTURE / "repo"
QUERIES = FIXTURE / "queries.jsonl"

# Recorded in docs/testing.md. A change that loses a question fails here.
KEYWORD_BASELINE = 0.94


def test_keyword_recall_holds_the_baseline() -> None:
    queries = load_queries(QUERIES)

    report = evaluate(REPO, queries, provider=get_provider("none"))

    assert report["queries"] == 50
    assert report["hybrid"] is None
    assert report["keyword"]["recall_at_10"] >= KEYWORD_BASELINE
    assert not (REPO / ".agentplane").exists()


def test_vector_provider_also_scores_hybrid(tmp_path: Path) -> None:
    queries = load_queries(QUERIES)[:3]
    state = tmp_path / "state"

    report = evaluate(REPO, queries, state_dir=state, provider=StubEmbeddingProvider())

    assert report["hybrid"] is not None
    assert (state / "index.db").is_file()


def test_missed_questions_are_named(tmp_path: Path) -> None:
    queries = [Query("zebra", ("README.md",)), Query("docking stations", ("README.md",))]

    report = evaluate(REPO, queries, provider=get_provider("none"))

    assert report["keyword"] == {"recall_at_10": 0.5, "missed": ["zebra"]}


def test_unknown_expected_path_is_an_error() -> None:
    with pytest.raises(ValueError, match=r"not indexed: src/nope\.py"):
        evaluate(REPO, [Query("price", ("src/nope.py",))], provider=get_provider("none"))


def test_pause_measures_nothing() -> None:
    with pytest.raises(RuntimeError, match="memory pressure"):
        evaluate(
            REPO,
            [Query("price", ("README.md",))],
            provider=StubEmbeddingProvider(),
            should_pause=lambda: True,
        )


@pytest.mark.parametrize(
    "line",
    ["nope", "[]", '{"q": " ", "expect": ["a"]}', '{"q": "a", "expect": []}', ""],
)
def test_bad_query_sets_are_refused(tmp_path: Path, line: str) -> None:
    path = tmp_path / "q.jsonl"
    path.write_text(line + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"q\.jsonl"):
        load_queries(path)


def test_cli_prints_recall_for_a_repository(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(REPO, repo)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    argv = ["--json", "search-eval", str(QUERIES), str(repo), "--provider", "none"]

    assert main(argv, env={}, cwd=tmp_path) == 0

    result = json.loads(capsys.readouterr().out)["result"]
    assert result["keyword"]["recall_at_10"] >= KEYWORD_BASELINE
    assert (repo / ".agentplane" / "index.db").is_file()


def test_cli_search_eval_waits_for_the_model_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class _Model(StubEmbeddingProvider):
        @property
        def name(self) -> str:
            return "ollama"

    monkeypatch.setattr("agentplane.cli.main.get_provider", lambda name, **_: _Model())
    cfg = tmp_path / "cfg" / "config.toml"
    argv = ["--config", str(cfg), "--json", "search-eval", str(QUERIES), str(REPO)]

    with host.model_slot(cfg.parent / host.LOCK_NAME):
        assert main(argv, env={}, cwd=tmp_path) == 1

    captured = capsys.readouterr()
    assert "another local model job" in captured.out + captured.err
