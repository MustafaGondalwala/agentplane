"""Lint probe: the ruff configuration rejects a silent except, typed or blind (K7).

The probe runs ruff on in-memory source placed under src/agentplane, so the
library rules apply. A silent handler must fail; a handler that logs must pass.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PROBE_PATH = "src/agentplane/_lint_probe.py"

SILENT_TYPED = """\
def read(text: str) -> int:
    try:
        return int(text)
    except ValueError:
        pass
    return 0
"""

SILENT_BLIND = """\
def read(text: str) -> int:
    try:
        return int(text)
    except Exception:
        pass
    return 0
"""

LOGGED = """\
import logging

log = logging.getLogger(__name__)


def read(text: str) -> int:
    try:
        return int(text)
    except ValueError:
        log.warning("bad int: %s", text)
        return 0
"""


def _ruff_check(source: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--stdin-filename",
            PROBE_PATH,
            "-",
        ],
        input=source,
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )


@pytest.mark.parametrize(
    "source",
    [SILENT_TYPED, SILENT_BLIND],
    ids=["typed-silent-except", "blind-silent-except"],
)
def test_lint_rejects_silent_except(source: str) -> None:
    result = _ruff_check(source)
    assert result.returncode != 0, result.stdout


def test_lint_accepts_logged_except() -> None:
    result = _ruff_check(LOGGED)
    assert result.returncode == 0, result.stdout + result.stderr
