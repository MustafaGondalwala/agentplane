"""Smoke test: the package imports and exposes a version string."""

from __future__ import annotations

import agentplane


def test_version_is_exposed() -> None:
    assert isinstance(agentplane.__version__, str)
    assert agentplane.__version__
