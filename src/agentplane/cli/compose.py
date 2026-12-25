"""Composition root: wires auth, router, MCP handler, HTTP server, and scheduler."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from agentplane.api.auth import AuthManager
from agentplane.api.routes import ApiRouter
from agentplane.api.server import DaemonServer
from agentplane.cli.autostart import real_home
from agentplane.cli.listen import FileListenerHealth
from agentplane.cli.project import (
    DEFAULT_PORT,
    default_config_path,
    ensure_bearer_token,
    read_bearer_token,
)
from agentplane.embeddings.host import LOCK_NAME
from agentplane.mcp.http import McpHttpHandler
from agentplane.scheduler.indexing import IndexJob
from agentplane.scheduler.loop import DaemonScheduler
from agentplane.services.clock import Clock, utc_now
from agentplane.services.notify import DesktopNotify, desktop_allowed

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
    interval_s: float = 10.0,
    config_path: Path | None = None,
    web_dir: Path | None = None,
    clock: Clock | None = None,
) -> DaemonRuntime:
    """Construct the daemon object graph from user config and ports."""
    clk = clock or utc_now

    def _trace(label: str) -> None:
        if os.environ.get("AGENTPLANE_DETACH_TRACE") == "1":
            os.write(1, f"daemon: {label}\n".encode())

    _trace("token")
    token = ensure_bearer_token(config_path, rotate=rotate)
    _trace("auth")
    auth = AuthManager(token, clock=clk, token_source=lambda: read_bearer_token(config_path))
    pair_code = auth.create_pair_code()
    _trace("router")
    background_jobs = None
    router = ApiRouter(
        config_path=config_path,
        clock=clk,
        listeners=FileListenerHealth,
        background_jobs=background_jobs,
    )
    mcp_handler = McpHttpHandler(
        config_path=config_path,
        clock=clk,
        listeners=FileListenerHealth,
        background_jobs=background_jobs,
    )
    _trace("bind")
    server = DaemonServer(
        port=port,
        auth=auth,
        router=router,
        mcp_handler=mcp_handler,
        web_dir=web_dir if web_dir is not None else _default_web_dir(),
    )
    # Recorded after the bind, so a failed start leaves the configured port alone.
    if port > 0:
        ensure_bearer_token(config_path, port=port)
    index_job = IndexJob(lock_path=(config_path or default_config_path()).parent / LOCK_NAME)
    notify = None
    if desktop_allowed(
        config_path=config_path,
        default_config=default_config_path(),
        home=Path.home(),
        real_home=real_home(),
    ):
        notify = DesktopNotify()
    scheduler = DaemonScheduler(
        config_path=config_path,
        interval_s=interval_s,
        clock=clk,
        listeners=FileListenerHealth,
        background_jobs=background_jobs,
        index_refresh=index_job.refresh,
        desktop_notify=notify,
    )
    return DaemonRuntime(server=server, scheduler=scheduler, auth=auth, pair_code=pair_code)
