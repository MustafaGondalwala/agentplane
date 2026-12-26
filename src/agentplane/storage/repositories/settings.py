"""Plane settings: key/value rows with defaults.

Defaults that named origin-plane agents are removed. A project sets those keys
explicitly (see docs/migration.md, section 6). Value validation is a service concern.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Final

__all__ = ["DEFAULT_SETTINGS", "all_settings", "get_setting", "set_setting"]

DEFAULT_SETTINGS: Final[Mapping[str, str]] = {
    # Agent id that alone may file/verify tickets and accept/decline concerns. No default id.
    "qa_agent": "",
    # Role address that master-tier agents also receive (in addition to their own id).
    "master_address": "master",
    # Safety stop: a thread pauses and escalates after this many replies without closing.
    "max_rounds": "20",
    # Minutes a receiver has to acknowledge (first reply / ticket start) before it is nudged.
    "ack_minutes": "10",
    # Agent that receives proposed knowledge entries (knowledge.* events). No default id.
    "knowledge_agent": "",
    # Comma-separated repo-relative globs of contract files; changing one makes a publish item.
    "contract_paths": "",
    # Stuck-rule thresholds in minutes.
    "stuck_silent_minutes": "10",
    "stuck_tool_minutes": "15",
    "stuck_deaf_minutes": "2",
    "stuck_waiting_minutes": "10",
    "stuck_stale_minutes": "60",
    # Controller nudges: minutes between two nudges, and how many nudges a task gets.
    "controller_nudge_cooldown_min": "15",
    "controller_max_nudges": "2",
    # Minutes a task waits in review before the controller nudges whoever must act.
    "controller_review_wait_min": "5",
    # N6: allow openai-compatible embedding hosts that are not loopback (ADR-0006).
    "index.allow_remote": "false",
    # ADR-0005: refuse (on), alert (warn), or skip (off) closing work without a knowledge report.
    "knowledge.require_report": "on",
    # Human only: let the daemon read the token counts in this machine's chat transcripts.
    "usage.read_transcripts": "false",
    # Human only: the same for the transcripts Antigravity keeps.
    "usage.read_antigravity": "false",
    # Human only: comma-separated paths and globs this project protects, on top of the built-in
    # patterns (domain/protected.py).
    "protected.paths": "",
    # Human only: what the master may do with small work: off, approve, or approve_and_merge.
    "master.permission": "off",
    # Human only: macOS notifications when a new approval or question waits. on or off.
    "notify.desktop": "on",
    # When false, pending or unknown CI does not block Gate 2 (failing CI still blocks).
    "ci.enabled": "true",
    # Human only: the command run on main plus the change before a merge. Empty refuses the merge.
    "merge.check": "",
}


def get_setting(conn: sqlite3.Connection, key: str) -> str:
    """Return a stored value, or the default, or an empty string for an unknown key."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row:
        return str(row["value"])
    return DEFAULT_SETTINGS.get(key, "")


def all_settings(conn: sqlite3.Connection) -> dict[str, str]:
    """Return every known setting: defaults overlaid with stored values."""
    merged = dict(DEFAULT_SETTINGS)
    for row in conn.execute("SELECT key, value FROM settings").fetchall():
        merged[str(row["key"])] = str(row["value"])
    return merged


def set_setting(conn: sqlite3.Connection, key: str, value: str, *, now: str) -> None:
    """Store a value, replacing any previous one for the key."""
    conn.execute(
        """
        INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (key, str(value), now),
    )
