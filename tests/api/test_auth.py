"""Tests for ADR-0002 authentication: bearer, pair codes, sessions, CSRF, Host/Origin."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentplane.api.auth import AuthManager
from agentplane.api.errors import ForbiddenError, UnauthorizedError

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, *, minutes: float = 0, hours: float = 0) -> None:
        self.now = self.now + timedelta(minutes=minutes, hours=hours)


def test_bearer_and_host_origin_checks() -> None:
    auth = AuthManager("secret-tok", clock=Clock())
    assert (
        auth.authenticate(
            {"Host": "127.0.0.1:8766", "Authorization": "Bearer secret-tok"},
            method="GET",
            port=8766,
        )
        == "bearer"
    )

    with pytest.raises(UnauthorizedError):
        auth.authenticate({"Host": "127.0.0.1:8766"}, method="GET", port=8766)
    with pytest.raises(UnauthorizedError):
        auth.authenticate(
            {"Host": "127.0.0.1:8766", "Authorization": "Bearer wrong"}, method="GET", port=8766
        )
    with pytest.raises(ForbiddenError):
        auth.authenticate(
            {"Host": "evil.com:8766", "Authorization": "Bearer secret-tok"}, method="GET", port=8766
        )
    with pytest.raises(ForbiddenError):
        auth.authenticate(
            {
                "Host": "127.0.0.1:8766",
                "Origin": "https://evil.com",
                "Authorization": "Bearer secret-tok",
            },
            method="POST",
            port=8766,
        )


def test_pair_code_single_use_ttl_and_session_csrf() -> None:
    clock = Clock()
    auth = AuthManager("tok", clock=clock)
    code = auth.create_pair_code()
    session = auth.exchange_pair_code(code)

    # Single-use: second exchange fails.
    with pytest.raises(UnauthorizedError):
        auth.exchange_pair_code(code)

    # Expired pair code fails.
    code2 = auth.create_pair_code()
    clock.advance(minutes=11)
    with pytest.raises(UnauthorizedError):
        auth.exchange_pair_code(code2)

    cookie_hdr = f"ap_session={session.session_id}"
    assert (
        auth.authenticate({"Host": "localhost:8766", "Cookie": cookie_hdr}, method="GET", port=8766)
        == "session"
    )

    with pytest.raises(ForbiddenError, match="CSRF"):
        auth.authenticate(
            {"Host": "localhost:8766", "Cookie": cookie_hdr}, method="POST", port=8766
        )

    assert (
        auth.authenticate(
            {
                "Host": "localhost:8766",
                "Cookie": cookie_hdr,
                "X-AgentPlane-CSRF": session.csrf_token,
            },
            method="POST",
            port=8766,
        )
        == "session"
    )

    # Rotate invalidates all sessions.
    auth.rotate_bearer_token("new-tok")
    with pytest.raises(UnauthorizedError):
        auth.authenticate({"Host": "localhost:8766", "Cookie": cookie_hdr}, method="GET", port=8766)

    # 12-hour session expiry.
    s2 = auth.exchange_pair_code(auth.create_pair_code())
    clock.advance(hours=12)
    with pytest.raises(UnauthorizedError):
        auth.authenticate(
            {"Host": "localhost:8766", "Cookie": f"ap_session={s2.session_id}"},
            method="GET",
            port=8766,
        )


def test_an_idle_session_expires_and_use_keeps_it_alive() -> None:
    clock = Clock()
    auth = AuthManager("tok", clock=clock)
    session = auth.exchange_pair_code(auth.create_pair_code())
    headers = {"Host": "localhost:8766", "Cookie": f"ap_session={session.session_id}"}

    for _ in range(3):
        clock.advance(hours=1.5)
        assert auth.authenticate(headers, method="GET", port=8766) == "session"
    clock.advance(hours=2)
    with pytest.raises(UnauthorizedError):
        auth.authenticate(headers, method="GET", port=8766)
