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
    # Comma-separated model slugs (prefix match) Cursor Task subagents may use; empty = any.
    "cursor_subagent_models": "",
    # Comma-separated model names (prefix match) Antigravity invoke_subagent may use; empty = any.
    "agy_subagent_models": "",
    # Agent that receives proposed knowledge entries (knowledge.* events). No default id.
    "knowledge_agent": "",
    # Comma-separated repo-relative globs of contract files; changing one makes a publish item.
    "contract_paths": "",
    # Activity monitoring: alert kinds that may wake the master.
    "wake_alerts": "agent.stuck.deaf,agent.stuck.bg_crashed",
    # Stuck-rule thresholds in minutes.
    "stuck_silent_minutes": "10",
    "stuck_tool_minutes": "15",
    "stuck_deaf_minutes": "2",
    "stuck_waiting_minutes": "10",
    "stuck_stale_minutes": "60",
    # External signal: JSON file of background jobs for the bg_crashed rule. Empty = disabled.
    "monitor_bg_jobs_file": "",
    # Master controller settings (assist | observe | off).
    "controller_mode": "assist",
    "controller_cooldown_m": "10",
    "controller_bg_idle_s": "180",
    # Minutes a task waits in review before the controller nudges whoever must act.
    "controller_review_wait_min": "5",
    # External signals: locks file and knowledge directory. Empty = disabled.
    "controller_locks_file": "",
    "controller_knowledge_dir": "",
    # N6: allow openai-compatible embedding hosts that are not loopback (ADR-0006).
    "index.allow_remote": "false",
    # ADR-0005: refuse (on), alert (warn), or skip (off) closing work without a knowledge report.
    "knowledge.require_report": "on",
    # Human only: let the daemon read the token counts in this machine's chat transcripts.
    "usage.read_transcripts": "false",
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
