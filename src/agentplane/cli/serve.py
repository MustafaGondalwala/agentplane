"""``agentplane serve`` CLI command (K4, ADR-0002)."""

from __future__ import annotations

import argparse
import signal
import sys
from collections.abc import Sequence
from pathlib import Path

from agentplane.cli.compose import build_daemon
from agentplane.cli.project import DEFAULT_PORT

__all__ = ["build_parser", "main"]


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for ``agentplane serve``."""
    parser = argparse.ArgumentParser(
        prog="agentplane serve",
        description="Run the local agentplane daemon (REST /v1, SSE, /mcp, dashboard, scheduler).",
    )
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help="Loopback port (default 8766)"
    )
    parser.add_argument(
        "--rotate",
        action="store_true",
        help="Rotate the bearer token and invalidate all active sessions.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=15.0,
        help="Scheduler sweep interval in seconds (default 15).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to user config TOML (defaults to ~/.config/agentplane/config.toml).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``agentplane serve``."""
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    runtime = build_daemon(
        port=args.port,
        rotate=args.rotate,
        interval_s=args.interval,
        config_path=args.config,
    )
    sys.stdout.write(f"agentplane daemon listening on http://127.0.0.1:{runtime.port}\n")
    sys.stdout.write(f"Open dashboard: {runtime.pair_url}\n")
    sys.stdout.flush()

    def _handle_signal(_signum: int, _frame: object) -> None:
        runtime.stop()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    runtime.serve_forever()
    return 0
