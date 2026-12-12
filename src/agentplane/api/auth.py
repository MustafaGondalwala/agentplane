"""ADR-0002 daemon authentication: bearer tokens, pair codes, sessions, CSRF, Host/Origin."""

from __future__ import annotations

import hmac
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from http.cookies import SimpleCookie

from agentplane.api.errors import ForbiddenError, UnauthorizedError
from agentplane.services.clock import Clock, utc_now

__all__ = [
    "PAIR_CODE_TTL",
    "SESSION_COOKIE_NAME",
    "SESSION_IDLE_TTL",
    "SESSION_TTL",
    "AuthManager",
    "BrowserSession",
]

SESSION_COOKIE_NAME = "ap_session"
CSRF_HEADER_NAME = "X-AgentPlane-CSRF"
PAIR_CODE_TTL = timedelta(minutes=10)
SESSION_TTL = timedelta(hours=12)
SESSION_IDLE_TTL = timedelta(hours=2)
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass
class BrowserSession:
    """In-memory browser session bound to an HttpOnly cookie and CSRF token."""

    session_id: str
    csrf_token: str
    created_at: datetime
    last_seen_at: datetime


class AuthManager:
    """Authenticates CLI/MCP bearer callers and paired browser sessions (ADR-0002)."""

    def __init__(
        self,
        bearer_token: str,
        *,
        clock: Clock | None = None,
        token_source: Callable[[], str | None] | None = None,
    ) -> None:
        """``token_source`` returns the configured token, so a rotation reaches a live daemon."""
        if not bearer_token:
            raise ValueError("bearer_token is required")
        self._bearer_token = bearer_token
        self._clock = clock or utc_now
        self._token_source = token_source
        self._rotation_lock = threading.Lock()
        self._pair_codes: dict[str, datetime] = {}
        self._sessions: dict[str, BrowserSession] = {}

    def rotate_bearer_token(self, new_token: str) -> None:
        """Replace the bearer token and invalidate all active pair codes and sessions."""
        if not new_token:
            raise ValueError("new_token is required")
        self._bearer_token = new_token
        self._pair_codes.clear()
        self._sessions.clear()

    def _apply_rotation(self) -> None:
        if self._token_source is None:
            return
        with self._rotation_lock:
            current = self._token_source()
            if current and current != self._bearer_token:
                self.rotate_bearer_token(current)

    def create_pair_code(self) -> str:
        """Issue a single-use 256-bit pair code valid for 10 minutes."""
        self._apply_rotation()
        now = self._clock()
        self._prune_expired(now)
        code = secrets.token_urlsafe(32)
        self._pair_codes[code] = now + PAIR_CODE_TTL
        return code

    def exchange_pair_code(self, code: str) -> BrowserSession:
        """Exchange a one-time pair code for a 12-hour ``BrowserSession``."""
        self._apply_rotation()
        now = self._clock()
        self._prune_expired(now)
        if not code:
            raise UnauthorizedError("pair code is required")
        expires_at = self._pair_codes.pop(code, None)
        if expires_at is None or expires_at <= now:
            raise UnauthorizedError("invalid or expired pair code")
        session = BrowserSession(
            session_id=secrets.token_urlsafe(32),
            csrf_token=secrets.token_urlsafe(32),
            created_at=now,
            last_seen_at=now,
        )
        self._sessions[session.session_id] = session
        return session

    def register_pair_code(self, code: str) -> None:
        """Accept a pair code made by the process that started the daemon (ADR-0002 §8)."""
        self._apply_rotation()
        if code:
            self._pair_codes[code] = self._clock() + PAIR_CODE_TTL

    def session_cookie_header(self, session: BrowserSession) -> str:
        """Build the ``Set-Cookie`` header value for ``session``."""
        max_age = int(SESSION_TTL.total_seconds())
        return (
            f"{SESSION_COOKIE_NAME}={session.session_id}; "
            f"HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}"
        )

    def check_host(self, host_header: str | None, *, port: int) -> None:
        """Refuse non-loopback ``Host`` headers to prevent DNS rebinding (ADR-0002 §7)."""
        allowed = {
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            "127.0.0.1",
            "localhost",
        }
        host = (host_header or "").strip().lower()
        if host not in allowed:
            raise ForbiddenError("invalid Host header", details={"host": host_header})

    def check_origin(self, origin_header: str | None, *, port: int) -> None:
        """Refuse cross-origin ``Origin`` headers on mutating requests (ADR-0002 §7)."""
        if not origin_header:
            return
        allowed = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        if origin_header.strip().lower() not in allowed:
            raise ForbiddenError(
                "cross-origin request forbidden", details={"origin": origin_header}
            )

    def authenticate(self, headers: Mapping[str, str], *, method: str, port: int) -> str:
        """Validate Host/Origin and either Bearer token or session cookie + CSRF."""
        lowered = {k.lower(): v for k, v in headers.items()}
        self.check_host(lowered.get("host"), port=port)
        upper_method = method.upper()
        if upper_method in _MUTATING_METHODS:
            self.check_origin(lowered.get("origin"), port=port)

        self._apply_rotation()
        auth_hdr = (lowered.get("authorization") or "").strip()
        if auth_hdr.lower().startswith("bearer "):
            token = auth_hdr[7:].strip()
            if hmac.compare_digest(token, self._bearer_token):
                return "bearer"
            raise UnauthorizedError("invalid bearer token")

        raw_cookie = lowered.get("cookie") or ""
        if raw_cookie:
            cookie = SimpleCookie()
            cookie.load(raw_cookie)
            morsel = cookie.get(SESSION_COOKIE_NAME)
            if morsel is not None:
                sid = morsel.value
                now = self._clock()
                self._prune_expired(now)
                session = self._sessions.get(sid)
                if session is None:
                    raise UnauthorizedError("invalid or expired session")
                if upper_method in _MUTATING_METHODS:
                    csrf = (lowered.get(CSRF_HEADER_NAME.lower()) or "").strip()
                    if not csrf or not hmac.compare_digest(csrf, session.csrf_token):
                        raise ForbiddenError("missing or invalid CSRF token")
                session.last_seen_at = now
                return "session"

        raise UnauthorizedError("authentication required")

    def session_csrf(self, headers: Mapping[str, str], *, port: int) -> str:
        """Return the CSRF token of the caller's browser session.

        A new tab has the session cookie but not the token the pair page received.
        The daemon sends no CORS headers, so another origin cannot read the answer.
        """
        lowered = {k.lower(): v for k, v in headers.items()}
        self.check_origin(lowered.get("origin"), port=port)
        if self.authenticate(headers, method="GET", port=port) != "session":
            raise UnauthorizedError("a browser session cookie is required")
        cookie = SimpleCookie()
        cookie.load(lowered.get("cookie") or "")
        return self._sessions[cookie[SESSION_COOKIE_NAME].value].csrf_token

    def _prune_expired(self, now: datetime) -> None:
        expired_codes = [c for c, exp in self._pair_codes.items() if exp <= now]
        for c in expired_codes:
            del self._pair_codes[c]
        expired_sessions = [
            sid
            for sid, sess in self._sessions.items()
            if (now - sess.created_at) >= SESSION_TTL
            or (now - sess.last_seen_at) >= SESSION_IDLE_TTL
        ]
        for sid in expired_sessions:
            del self._sessions[sid]
