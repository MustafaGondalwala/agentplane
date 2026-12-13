"""Over-long or refused chunks never end an index run (cnc_50433563b9)."""

from __future__ import annotations

import io
import itertools
import json
import logging
import subprocess
import urllib.error
import urllib.request
from collections.abc import Sequence
from email.message import Message
from pathlib import Path

import pytest

from agentplane.domain.chunk import EmbeddingRejectedError
from agentplane.embeddings import OllamaEmbeddingProvider, StubEmbeddingProvider, providers
from agentplane.services.chunk import chunk_from_scan
from agentplane.services.index import search, sync_index
from agentplane.services.scan import run_scan


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for name, text in files.items():
        (repo / name).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)  # noqa: S607
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)  # noqa: S607
    return repo


def test_long_chunks_are_split_at_line_breaks_and_lose_nothing(tmp_path: Path) -> None:
    body = "\n".join(f"    value_{i} = '{'x' * 80}'" for i in range(100))
    minified = "y" * 7000
    repo = _repo(tmp_path, {"big.py": f"def big():\n{body}\n", "one.txt": f"{minified}\n"})

    chunks = chunk_from_scan(run_scan(repo), root=repo)

    assert max(len(c.text) for c in chunks) <= 3000
    big = [c for c in chunks if c.path == "big.py"]
    assert "\n".join(c.text for c in big) == f"def big():\n{body}"
    assert {c.symbol for c in big} == {"big"}
    assert (big[0].start_line, big[-1].end_line) == (1, 101)
    assert all(b.start_line == a.end_line + 1 for a, b in itertools.pairwise(big))
    one = [c for c in chunks if c.path == "one.txt"]
    assert "".join(c.text for c in one) == minified
    assert {c.symbol for c in one} == {"lines:1-1"}


class _Picky(StubEmbeddingProvider):
    """Refuses any batch that holds the word ``poison``."""

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        if any("poison" in text for text in texts):
            raise EmbeddingRejectedError("input refused")
        return super().embed(texts)


def test_a_rejected_chunk_is_skipped_and_the_rest_are_embedded(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    repo = _repo(tmp_path, {"a.txt": "alpha\n", "b.txt": "poison\n", "c.txt": "gamma\n"})
    state = tmp_path / "state"

    with caplog.at_level(logging.WARNING):
        first = sync_index(repo, state_dir=state, provider=_Picky())
    again = sync_index(repo, state_dir=state, provider=_Picky())

    assert (first["embedded"], first["rejected"], first["chunks_total"]) == (2, 1, 3)
    assert "b.txt:1-1" in caplog.text
    assert [hit.path for hit in search(state, "poison")] == ["b.txt"]
    assert (again["reused"], again["embedded"], again["rejected"]) == (2, 0, 1)


def test_a_forced_run_keeps_the_vector_of_a_chunk_now_rejected(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"b.txt": "poison\n"})
    state = tmp_path / "state"
    sync_index(repo, state_dir=state, provider=StubEmbeddingProvider())

    report = sync_index(repo, state_dir=state, provider=_Picky(), force=True)

    assert report["rejected"] == 1
    assert [hit.source for hit in search(state, "poison", provider=StubEmbeddingProvider())] == [
        "both"
    ]


def _model(monkeypatch: pytest.MonkeyPatch, *, limit: int, status: int, error: str) -> list[int]:
    """Answer like Ollama, refusing prompts over ``limit``; returns the lengths asked for."""
    asked: list[int] = []

    def fake_open(req: urllib.request.Request, *, timeout_s: float) -> io.BytesIO:
        assert isinstance(req.data, bytes)
        size = len(json.loads(req.data)["prompt"])
        asked.append(size)
        if size > limit:
            body = io.BytesIO(json.dumps({"error": error}).encode())
            raise urllib.error.HTTPError(req.full_url, status, "refused", Message(), body)
        return io.BytesIO(b'{"embedding": [1.0]}')

    monkeypatch.setattr(providers, "_open", fake_open)
    return asked


_TOO_LONG = "the input length exceeds the context length"


def test_ollama_truncates_an_over_long_input(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _model(monkeypatch, limit=1000, status=500, error=_TOO_LONG)

    assert OllamaEmbeddingProvider().embed(["z" * 3000]) == [[1.0]]
    assert asked == [3000, 1500, 750]


@pytest.mark.parametrize(
    ("status", "error", "rejected"),
    [(500, _TOO_LONG, True), (500, "unsupported value: NaN", True), (404, "no model", False)],
)
def test_ollama_tells_a_refused_input_from_a_broken_server(
    monkeypatch: pytest.MonkeyPatch, status: int, error: str, rejected: bool
) -> None:
    _model(monkeypatch, limit=0, status=status, error=error)

    with pytest.raises(RuntimeError, match=error) as caught:
        OllamaEmbeddingProvider().embed(["z" * 100])
    assert isinstance(caught.value, EmbeddingRejectedError) is rejected
