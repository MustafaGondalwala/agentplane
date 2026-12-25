"""Stdlib ThreadingHTTPServer for the agentplane daemon (127.0.0.1 only, ADR-0002)."""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from agentplane.api.auth import AuthManager
from agentplane.api.errors import (
    ApiError,
    ForbiddenError,
    InternalError,
    NotFoundError,
    error_envelope,
)
from agentplane.api.events import iter_sse_frames
from agentplane.api.routes import ApiRouter
from agentplane.mcp.http import McpHttpHandler

__all__ = ["DaemonServer"]

log = logging.getLogger(__name__)

_MAX_BODY_BYTES = 4 * 1024 * 1024
# An attached file of 5 MB, as base64 inside JSON.
_MAX_ATTACH_BODY_BYTES = 8 * 1024 * 1024
# The pair exchange needs no credentials and carries one short code.
_MAX_PAIR_BODY_BYTES = 4 * 1024

_PAIR_HTML = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>AgentPlane Pair</title></head>
<body>
<div id="status">Pairing…</div>
<script>
(async function () {
  const hash = window.location.hash || "";
  const code = hash.startsWith("#") ? hash.slice(1) : hash;
  history.replaceState(null, "", window.location.pathname + window.location.search);
  const el = document.getElementById("status");
  if (!code) { el.textContent = "Expired or missing pairing code."; return; }
  const res = await fetch("/v1/auth/pair", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({code})
  });
  if (res.ok) {
    const data = await res.json();
    // Web storage is per origin, port included; the cookie is not (ADR-0002).
    localStorage.setItem("ap_csrf", data.csrf_token || "");
    window.location.replace("/");
  } else {
    el.textContent = "This link is invalid or has expired. "
      + "In a terminal, run agentplane serve --detach --restart, then open the link it prints.";
  }
})();
</script>
</body>
</html>
"""


PID_HEADER = "X-Agentplane-Pid"


class _DaemonHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        auth: AuthManager,
        router: ApiRouter,
        mcp_handler: McpHttpHandler | None = None,
        web_dir: Path | None = None,
    ) -> None:
        self.auth = auth
        self.router = router
        self.mcp_handler = mcp_handler
        self.web_dir = web_dir
        super().__init__(server_address, _RequestHandler)

    def server_bind(self) -> None:
        """Bind without the ``socket.getfqdn`` reverse lookup ``HTTPServer`` does.

        The lookup can take seconds on some macOS hosts, and a loopback daemon has no use for it.
        """
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = port


class _RequestHandler(BaseHTTPRequestHandler):
    server: _DaemonHTTPServer
    # Socket timeout, so a client that stops sending does not hold a thread.
    timeout = 30.0

    def log_message(self, format: str, *args: Any) -> None:
        log.debug(format, *args)

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if self.path.partition("?")[0] == "/v1/health":
            # Lets ``serve --restart`` prove which process holds the port before a signal.
            self.send_header(PID_HEADER, str(os.getpid()))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_empty(self, status: int) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _send_html(self, status: int, html: str) -> None:
        raw = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self, limit: int = _MAX_BODY_BYTES) -> dict[str, Any]:
        length_raw = self.headers.get("Content-Length") or "0"
        try:
            length = max(0, int(length_raw))
        except ValueError:
            length = 0
        if length == 0:
            return {}
        if length > limit:
            raise ForbiddenError("request body is too large", details={"limit_bytes": limit})
        try:
            raw = self.rfile.read(length)
        except TimeoutError as err:
            raise ForbiddenError("request body did not arrive in time") from err
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _port(self) -> int:
        return int(self.server.server_address[1])

    def _handle_request(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        headers = {k.lower(): v for k, v in self.headers.items()}
        project_meta: dict[str, Any] | None = None

        try:
            port = self._port()
            if path == "/pair" and method == "GET":
                self.server.auth.check_host(headers.get("host"), port=port)
                self._send_html(200, _PAIR_HTML)
                return

            if path == "/v1/auth/pair" and method == "POST":
                self.server.auth.check_host(headers.get("host"), port=port)
                self.server.auth.check_origin(headers.get("origin"), port=port)
                body = self._read_json_body(_MAX_PAIR_BODY_BYTES)
                session = self.server.auth.exchange_pair_code(str(body.get("code") or ""))
                self._send_json(
                    200,
                    {"csrf_token": session.csrf_token, "expires_in": 43200},
                    extra_headers={"Set-Cookie": self.server.auth.session_cookie_header(session)},
                )
                return

            if path.startswith("/v1/"):
                auth = self.server.auth.authenticate(headers, method=method, port=port)
                parts = [p for p in path.split("/") if p]
                if len(parts) >= 3 and parts[0] == "v1" and parts[1] == "projects":
                    resolved = self.server.router.resolve_project_for_route(parts[2])
                    project_meta = resolved.to_meta()
                    if method == "GET" and len(parts) == 4 and parts[3] == "events":
                        raw_since = (query.get("since_seq") or ["0"])[0]
                        try:
                            since_seq = max(0, int(raw_since))
                        except ValueError:
                            since_seq = 0
                        self._send_sse(resolved.state_dir, since_seq=since_seq)
                        return
                attaching = len(parts) == 6 and parts[3] == "tasks" and parts[5] == "files"
                limit = _MAX_ATTACH_BODY_BYTES if attaching else _MAX_BODY_BYTES
                body = self._read_json_body(limit) if method in ("POST", "PUT", "PATCH") else {}
                resp = self.server.router.handle(method, path, query=query, body=body, auth=auth)
                self._send_json(resp.status, resp.body, extra_headers=resp.headers)
                return

            if (path == "/mcp" or path.startswith("/mcp/")) and method == "POST":
                self.server.auth.authenticate(headers, method=method, port=port)
                handler = self.server.mcp_handler or McpHttpHandler()
                parts = [p for p in path.split("/") if p]
                project_id = parts[1] if len(parts) >= 2 else None
                if project_id:
                    project_meta = self.server.router.resolve_project_for_route(
                        project_id
                    ).to_meta()
                body = self._read_json_body()
                agent_hdr = headers.get("x-agentplane-agent")
                st_code, rpc_resp = handler.handle_http(project_id, body, agent_id=agent_hdr)
                if rpc_resp is None:
                    self._send_empty(st_code)
                else:
                    self._send_json(st_code, rpc_resp)
                return

            if method == "GET" and self._try_static(path):
                return

            raise NotFoundError(f"not found: {path}")
        except ApiError as err:
            self._send_json(err.http_status, error_envelope(err, project=project_meta))
        except Exception:
            log.exception("unexpected error handling %s %s", method, path)
            internal = InternalError("internal server error")
            self._send_json(500, error_envelope(internal, project=project_meta))

    def _send_sse(self, state_dir: Path, *, since_seq: int) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        for frame in iter_sse_frames(state_dir, since_seq=since_seq):
            self.wfile.write(frame)
        self.wfile.flush()

    def _try_static(self, path: str) -> bool:
        web_dir = self.server.web_dir
        if web_dir is None or not web_dir.is_dir():
            return False
        rel = path.lstrip("/") or "index.html"
        target = (web_dir / rel).resolve()
        if not target.is_relative_to(web_dir.resolve()) or not target.is_file():
            target = (web_dir / "index.html").resolve()
            if not target.is_file():
                return False
        ctype, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)
        return True

    def do_GET(self) -> None:
        self._handle_request("GET")

    def do_POST(self) -> None:
        self._handle_request("POST")

    def do_PUT(self) -> None:
        self._handle_request("PUT")

    def do_PATCH(self) -> None:
        self._handle_request("PATCH")

    def do_DELETE(self) -> None:
        self._handle_request("DELETE")


class DaemonServer:
    """Lifecycle wrapper around the loopback ``ThreadingHTTPServer``."""

    def __init__(
        self,
        *,
        port: int = 8766,
        auth: AuthManager,
        router: ApiRouter,
        mcp_handler: McpHttpHandler | None = None,
        web_dir: Path | None = None,
    ) -> None:
        self._httpd = _DaemonHTTPServer(
            ("127.0.0.1", int(port)),
            auth=auth,
            router=router,
            mcp_handler=mcp_handler,
            web_dir=web_dir,
        )
        self._thread: threading.Thread | None = None
        self._serving = False

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    def start_background(self) -> None:
        """Start serving in a daemon thread (used in tests and embedded runners)."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._serving = True
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()

    def serve_forever(self) -> None:
        """Block serving requests until ``stop()`` is called."""
        self._serving = True
        try:
            self._httpd.serve_forever()
        finally:
            self._serving = False

    def stop(self) -> None:
        """Shut down the HTTP server and close its socket."""
        if self._serving:
            self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
