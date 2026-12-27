"""Shared test settings.

Every test has a time limit, so one blocked wait fails with a stack instead of hanging the run.
The limit is 120 seconds, or the number of seconds in ``AGENTPLANE_TEST_TIMEOUT``.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
from collections.abc import Iterator

import pytest

_DEFAULT_LIMIT = 120.0


def time_limit() -> float:
    """The per-test limit in seconds."""
    raw = os.environ.get("AGENTPLANE_TEST_TIMEOUT", "")
    try:
        value = float(raw) if raw else _DEFAULT_LIMIT
    except ValueError:
        return _DEFAULT_LIMIT
    return value if value > 0 else _DEFAULT_LIMIT


@pytest.fixture(autouse=True)
def _per_test_time_limit(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail the test that runs longer than the limit; POSIX, main thread only."""
    usable = (
        sys.platform != "win32"
        and hasattr(signal, "setitimer")
        and threading.current_thread() is threading.main_thread()
    )
    if not usable:
        yield
        return
    limit = time_limit()

    def expired(signum: int, frame: object) -> None:
        pytest.fail(
            f"{request.node.nodeid} ran longer than {limit:g} seconds "
            "(set AGENTPLANE_TEST_TIMEOUT to change the limit)",
            pytrace=True,
        )

    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, limit)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


@pytest.fixture(autouse=True, scope="session")
def _git_reads_no_settings_of_this_user(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[None]:
    """git must not read the settings or ignore files of whoever runs the tests.

    An ignore list that names a file a test writes, such as AGENTS.md, changed the result.
    """
    folder = tmp_path_factory.mktemp("git-settings")
    settings = folder / "gitconfig"
    settings.write_text("[user]\n\tname = test\n\temail = test@example.invalid\n")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GIT_CONFIG_GLOBAL", str(settings))
        patch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        patch.setenv("XDG_CONFIG_HOME", str(folder / "xdg"))
        yield
