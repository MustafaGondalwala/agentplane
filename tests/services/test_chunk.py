"""Chunking from scan symbols (D2)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from agentplane.domain.chunk import content_hash
from agentplane.services.chunk import chunk_from_scan
from agentplane.services.scan import run_scan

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


def test_content_hash_stable() -> None:
    assert content_hash("a\nb") == content_hash("a\r\nb")


def test_python_function_is_one_chunk(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    scan = run_scan(repo)
    chunks = chunk_from_scan(scan, root=repo)
    add_chunks = [c for c in chunks if c.path.endswith("util.py") and c.symbol == "add"]
    assert len(add_chunks) == 1
    assert "def add" in add_chunks[0].text
    greeter = [c for c in chunks if c.symbol == "Greeter"]
    assert greeter


def test_window_chunk_for_markdown(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    scan = run_scan(repo)
    chunks = chunk_from_scan(scan, root=repo)
    docs = [c for c in chunks if c.path.startswith("docs/")]
    assert docs
    assert all(c.content_hash for c in docs)


def test_module_code_windows_stay_small_and_outside_symbols(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    functions = "".join(
        f"X{n} = {n}\n\n\n@functools.cache\ndef f{n}() -> int:\n" + "    pass\n" * 40 + "\n\n"
        for n in range(40)
    )
    table = "".join(f"ROW_{n} = {n}\n" for n in range(150))
    (repo / "src" / "mini_py" / "big.py").write_text(
        f"import functools\n\n\n{functions}{table}", encoding="utf-8"
    )
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)

    chunks = chunk_from_scan(run_scan(repo), root=repo)

    big = [c for c in chunks if c.path.endswith("big.py")]
    windows = [c for c in big if c.symbol.startswith("lines:")]
    symbols = [c for c in big if not c.symbol.startswith("lines:")]
    assert len(symbols) == 40
    assert all(c.text.startswith("@functools.cache\ndef f") for c in symbols)
    assert max(c.end_line - c.start_line + 1 for c in windows) <= 60
    for window in windows:
        assert window.text.strip()
        for symbol in symbols:
            assert window.end_line < symbol.start_line or window.start_line > symbol.end_line
    lines_seen = {n for c in big for n in range(c.start_line, c.end_line + 1)}
    text = (repo / "src" / "mini_py" / "big.py").read_text(encoding="utf-8").splitlines()
    assert all(n in lines_seen for n, line in enumerate(text, start=1) if line.strip())
