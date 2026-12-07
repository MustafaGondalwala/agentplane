"""Per-runtime hook event mappings and activity recording (docs/migration.md fix 3)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from agentplane.services import monitor
from agentplane.services.clock import Clock

__all__ = ["EVENT_MAP", "handle_hook"]

EVENT_MAP: Final[dict[str, dict[str, str]]] = {
    "claude": {
        "SessionStart": "session_start",
        "UserPromptSubmit": "prompt",
        "PreToolUse": "pre_tool",
        "PostToolUse": "post_tool",
        "PostToolUseFailure": "tool_fail",
        "Stop": "stop",
        "Notification": "notification",
        "SessionEnd": "session_end",
    },
    "cursor": {
        "sessionStart": "session_start",
        "beforeSubmitPrompt": "prompt",
        "preToolUse": "pre_tool",
        "postToolUse": "post_tool",
        "postToolUseFailure": "tool_fail",
        "stop": "stop",
        "sessionEnd": "session_end",
        "subagentStart": "subagent_start",
        "subagentStop": "subagent_stop",
    },
    "antigravity": {
        "SessionStart": "session_start",
        "PreInvocation": "prompt",
        "PreToolUse": "pre_tool",
        "PostToolUse": "post_tool",
        "Stop": "stop",
    },
}


def handle_hook(
    runtime: str,
    event: str,
    payload: Mapping[str, Any],
    *,
    state_dir: Path | str,
    clock: Clock | None = None,
) -> bool:
    """Record a runtime hook event using the per-runtime allow-listed mapping."""
    return monitor.record_hook(
        runtime,
        event,
        payload,
        state_dir=state_dir,
        event_map=EVENT_MAP,
        clock=clock,
    )
