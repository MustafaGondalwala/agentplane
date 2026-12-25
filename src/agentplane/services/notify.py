"""macOS notifications for a new approval or a new question to the human."""

from __future__ import annotations

import logging
import platform
import re
import sqlite3
import subprocess
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from agentplane.storage.db import database_file, read_connection
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import talk as talk_repo
from agentplane.storage.repositories import workflow as workflow_repo

__all__ = ["DesktopNotify", "clean_text", "desktop_allowed"]

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_MAX = 120
_READ_ERRORS = (OSError, sqlite3.Error, ValueError, RuntimeError)
NotifyFn = Callable[[str, str], None]
log = logging.getLogger(__name__)


def clean_text(value: str, *, limit: int = _MAX) -> str:
    """Drop control characters and cut the text so it is safe as an osascript argument."""
    text = _CONTROL.sub(" ", value).strip()
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def desktop_allowed(
    *,
    config_path: Path | None,
    default_config: Path,
    home: Path,
    real_home: Path | None,
    system: str | None = None,
) -> bool:
    """True only for the user's own daemon on macOS, never for a scratch HOME or config."""
    if (system or platform.system()) != "Darwin":
        return False
    if real_home is None or home.resolve() != real_home.resolve():
        return False
    chosen = (config_path or default_config).resolve()
    return chosen == default_config.resolve()


def _osascript(title: str, body: str) -> None:
    script = (
        "on run argv\ndisplay notification (item 1 of argv) with title (item 2 of argv)\nend run"
    )
    subprocess.run(  # noqa: S603
        ["/usr/bin/osascript", "-e", script, "--", body, title],
        check=False,
        capture_output=True,
        timeout=5,
    )


def _task_title(conn: sqlite3.Connection, task_id: object) -> str:
    task = workflow_repo.get_task(conn, str(task_id))
    if task and task.get("title"):
        return str(task["title"])
    return str(task_id)


def _items(state_dir: Path, project_name: str) -> list[tuple[str, str, str]]:
    """Pending gates and open questions to the human, as (id, title, body)."""
    if not database_file(state_dir).exists():
        return []
    found: list[tuple[str, str, str]] = []
    with read_connection(state_dir) as conn:
        if settings_repo.get_setting(conn, "notify.desktop") == "off":
            return []
        for gate in workflow_repo.pending_gates(conn, gate_type=None):
            plan = gate.get("gate_type") == "plan_approval"
            kind = "Plan to approve" if plan else "Result to approve"
            body = f"{kind}: {_task_title(conn, gate.get('task_id'))}"
            found.append((f"gate:{gate['gate_id']}", project_name, body))
        for thread in talk_repo.open_threads(conn):
            if thread.get("to_agent") == "human":
                who = thread.get("from_agent") or "a chat"
                subject = thread.get("subject") or ""
                found.append(
                    (
                        f"thread:{thread['thread_id']}",
                        project_name,
                        f"Question from {who}: {subject}",
                    )
                )
    return found


class DesktopNotify:
    """Announce each new gate or question once. What already waited at start stays quiet."""

    def __init__(self, *, notify: NotifyFn | None = None) -> None:
        self._notify = notify or _osascript
        self._seen: dict[str, set[str]] = {}
        self._logged: set[str] = set()

    def tick(self, projects: Iterable[tuple[str, str, Path]]) -> list[dict[str, Any]]:
        announced: list[dict[str, Any]] = []
        for project_id, project_name, state_dir in projects:
            try:
                current = _items(state_dir, project_name)
            except _READ_ERRORS as exc:
                if project_id not in self._logged:
                    self._logged.add(project_id)
                    log.warning("notify skips project %s: %s", project_id, exc)
                continue
            ids = {item[0] for item in current}
            known = self._seen.get(project_id)
            if known is None:
                # First successful read: remember what already waited, announce nothing.
                self._seen[project_id] = ids
                continue
            for item_id, title, body in current:
                if item_id in known:
                    continue
                try:
                    self._notify(clean_text(title), clean_text(body))
                except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
                    if project_id not in self._logged:
                        self._logged.add(project_id)
                        log.warning("notify send failed for %s: %s", project_id, exc)
                    continue
                announced.append({"project": project_id, "id": item_id, "body": clean_text(body)})
            known.update(ids)
        return announced
