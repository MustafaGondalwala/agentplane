"""The per-test time limit (tests/conftest.py) fails a blocked test with its name."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import time_limit

_ROOT = Path(__file__).resolve().parents[1]


def _run(tmp_path: Path, body: str, limit: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / "test_case.py").write_text(body, encoding="utf-8")
    env = {**os.environ, "AGENTPLANE_TEST_TIMEOUT": limit}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "tests.conftest", "-q", "test_case.py"],
        cwd=tmp_path,
        env={**env, "PYTHONPATH": str(_ROOT)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_a_blocked_test_fails_with_its_name(tmp_path: Path) -> None:
    result = _run(tmp_path, "import time\n\ndef test_blocked():\n    time.sleep(30)\n", "1")
    assert result.returncode == 1
    assert "test_blocked" in result.stdout
    assert "ran longer than 1 seconds" in result.stdout


def test_a_fast_test_passes_under_the_limit(tmp_path: Path) -> None:
    result = _run(tmp_path, "def test_fast():\n    assert 1 + 1 == 2\n", "30")
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize(
    ("raw", "expected"), [("", 120.0), ("abc", 120.0), ("0", 120.0), ("7", 7.0)]
)
def test_the_limit_comes_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: float
) -> None:
    monkeypatch.setenv("AGENTPLANE_TEST_TIMEOUT", raw)
    assert time_limit() == expected
