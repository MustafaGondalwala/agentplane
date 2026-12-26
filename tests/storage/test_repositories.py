"""Repositories on a real migrated database: agents, settings and session bindings."""

from __future__ import annotations

from pathlib import Path

from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, sessions, settings


def _register(conn: object, agent_id: str, **over: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "role": "coding",
        "tier": "worker",
        "parent_agent": None,
        "runtime": "claude",
        "session_ref": None,
        "status": "active",
        "owned_paths": [],
        "metadata": {},
        "now": "2026-12-06T10:00:00Z",
    }
    fields.update(over)
    return agents.upsert_agent(conn, agent_id=agent_id, **fields)  # type: ignore[arg-type]


def test_upsert_keeps_first_registration_time(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        first = _register(conn, "ap-core", now="2026-12-06T10:00:00Z")
        second = _register(conn, "ap-core", now="2026-12-06T11:00:00Z", status="idle")
    assert first["registered_at"] == "2026-12-06T10:00:00Z"
    assert second["registered_at"] == "2026-12-06T10:00:00Z"
    assert second["last_seen"] == "2026-12-06T11:00:00Z"
    assert second["status"] == "idle"


def test_owned_paths_and_metadata_round_trip(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _register(conn, "ap-core", owned_paths=["src/agentplane/"], metadata={"k": 1})
        row = agents.get_agent(conn, "ap-core")
    assert row is not None
    assert row["owned_paths"] == ["src/agentplane/"]
    assert row["metadata"] == {"k": 1}


def test_shown_marks_keep_other_metadata_keys(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _register(
            conn,
            "ap-qa",
            metadata={"k": 1, "finished": {"at": "t", "by": "human", "handover": None}},
        )
        agents.set_shown_marks(conn, "ap-qa", {"tkt_1": "2026-12-06T10:00:00Z"})
        row = agents.get_agent(conn, "ap-qa")
        marks = agents.shown_marks(conn, "ap-qa")
        agents.set_shown_marks(conn, "ap-qa", {})
        cleared = agents.get_agent(conn, "ap-qa")
    assert row is not None
    assert marks == {"tkt_1": "2026-12-06T10:00:00Z"}
    assert row["metadata"]["k"] == 1
    assert row["metadata"]["finished"] == {"at": "t", "by": "human", "handover": None}
    assert cleared is not None
    assert "shown_wake" not in cleared["metadata"]
    assert cleared["metadata"]["k"] == 1
    assert cleared["metadata"]["finished"]["by"] == "human"


def test_touch_updates_status_and_reports_unknown_agents(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _register(conn, "ap-core")
        touched = agents.touch_agent(conn, "ap-core", status="busy", session_ref=None, now="t2")
        missing = agents.touch_agent(conn, "nobody", status=None, session_ref=None, now="t2")
    assert touched is not None and touched["status"] == "busy" and touched["last_seen"] == "t2"
    assert missing is None


def test_list_filters_by_role_and_status(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _register(conn, "ap-core", role="coding", now="t1")
        _register(conn, "ap-qa", role="qa", status="idle", now="t2")
        coding = agents.list_agents(conn, role="coding")
        idle = agents.list_agents(conn, status="idle")
        everyone = agents.list_agents(conn)
    assert [a["agent_id"] for a in coding] == ["ap-core"]
    assert [a["agent_id"] for a in idle] == ["ap-qa"]
    assert [a["agent_id"] for a in everyone] == ["ap-core", "ap-qa"]


def test_master_addresses_include_the_alias(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _register(conn, "dev-mcp-agent-1", tier="master")
        _register(conn, "ap-core")
        assert agents.addresses(conn, "dev-mcp-agent-1") == ["dev-mcp-agent-1", "master"]
        assert agents.addresses(conn, "ap-core") == ["ap-core"]


def test_settings_default_then_override(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert settings.get_setting(conn, "max_rounds") == "20"
        assert settings.get_setting(conn, "unknown_key") == ""
        settings.set_setting(conn, "max_rounds", "30", now="t")
        merged = settings.all_settings(conn)
    assert merged["max_rounds"] == "30"
    assert merged["ack_minutes"] == "10"


def test_no_default_agent_ids_are_built_in(tmp_path: Path) -> None:
    assert settings.DEFAULT_SETTINGS["qa_agent"] == ""
    assert settings.DEFAULT_SETTINGS["knowledge_agent"] == ""


_REMOVED_UNREAD_SETTINGS = (
    "cursor_subagent_models",
    "agy_subagent_models",
    "wake_alerts",
    "monitor_bg_jobs_file",
    "controller_mode",
    "controller_cooldown_m",
    "controller_bg_idle_s",
    "controller_locks_file",
    "controller_knowledge_dir",
)


def test_settings_nothing_reads_are_gone_and_the_controller_keys_have_defaults(
    tmp_path: Path,
) -> None:
    for key in _REMOVED_UNREAD_SETTINGS:
        assert key not in settings.DEFAULT_SETTINGS, key
    assert settings.DEFAULT_SETTINGS["controller_nudge_cooldown_min"] == "15"
    assert settings.DEFAULT_SETTINGS["controller_max_nudges"] == "2"


def test_a_stored_value_of_a_removed_setting_breaks_nothing(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        settings.set_setting(conn, "controller_mode", "off", now="t1")
        assert settings.get_setting(conn, "controller_mode") == "off"
        merged = settings.all_settings(conn)
        assert merged["controller_mode"] == "off"
        assert merged["max_rounds"] == "20"


def test_session_bind_resolve_and_rebind(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        sessions.bind_session(conn, "sess-1", "ap-core", runtime="claude", now="t1")
        assert sessions.resolve_session(conn, " sess-1 ") == "ap-core"
        sessions.bind_session(conn, "sess-1", "ap-qa", runtime="claude", now="t2")
        assert sessions.resolve_session(conn, "sess-1") == "ap-qa"
        assert sessions.resolve_session(conn, "never-bound") is None
        assert [s["session_id"] for s in sessions.sessions_for_agent(conn, "ap-qa")] == ["sess-1"]
