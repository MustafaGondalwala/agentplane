"""Composition root: wires auth, router, MCP handler, HTTP server, and scheduler."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from agentplane.api.auth import AuthManager
from agentplane.api.routes import ApiRouter
from agentplane.api.server import DaemonServer
from agentplane.cli.project import DEFAULT_PORT, ensure_bearer_token
from agentplane.mcp.http import McpHttpHandler
from agentplane.scheduler.loop import DaemonScheduler
from agentplane.services.clock import Clock, utc_now

__all__ = ["DaemonRuntime", "build_daemon"]


@dataclass
class DaemonRuntime:
    """Running or ready-to-run daemon components with a single ``start`` / ``stop`` lifecycle."""

    server: DaemonServer
    scheduler: DaemonScheduler
    auth: AuthManager
    pair_code: str

    @property
    def port(self) -> int:
        return self.server.port

    @property
    def pair_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/pair#{self.pair_code}"

    def start_background(self) -> None:
        self.scheduler.start()
        self.server.start_background()

    def serve_forever(self) -> None:
        self.scheduler.start()
        try:
            self.server.serve_forever()
        finally:
            self.stop()

    def stop(self) -> None:
        self.scheduler.stop()
        self.server.stop()


def _default_web_dir() -> Path | None:
    candidate = Path(__file__).resolve().parent.parent / "web"
    return candidate if candidate.is_dir() else None


def build_daemon(
    *,
    port: int = DEFAULT_PORT,
    rotate: bool = False,
    interval_s: float = 15.0,
    config_path: Path | None = None,
    web_dir: Path | None = None,
    clock: Clock | None = None,
) -> DaemonRuntime:
    """Construct the daemon object graph from user config and ports."""
    clk = clock or utc_now
    token = ensure_bearer_token(config_path, rotate=rotate, port=port if port > 0 else None)
    auth = AuthManager(token, clock=clk)
    pair_code = auth.create_pair_code()
    router = ApiRouter(config_path=config_path, clock=clk)
    mcp_handler = McpHttpHandler(config_path=config_path, clock=clk)
    server = DaemonServer(
        port=port,
        auth=auth,
        router=router,
        mcp_handler=mcp_handler,
        web_dir=web_dir if web_dir is not None else _default_web_dir(),
    )
    scheduler = DaemonScheduler(
        config_path=config_path,
        interval_s=interval_s,
        clock=clk,
    )
    return DaemonRuntime(server=server, scheduler=scheduler, auth=auth, pair_code=pair_code)
