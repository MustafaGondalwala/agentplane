"""Event bus service: publish validation, poll, cursor and aliases (services/bus.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.services import bus
from agentplane.storage.db import write_connection

NOW = "2026-12-06T10:00:00+00:00"


def test_publish_defaults_channel_and_validates_required_fields(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        event = bus.publish(
            conn,
            channel="",
            from_agent="ap-core",
            to_agent="ap-qa",
            kind="ask.new",
            summary="hi",
            now=NOW,
        )
        with pytest.raises(ValueError, match="from_agent and to_agent"):
            bus.publish(
                conn,
                channel="chat",
                from_agent="",
                to_agent="ap-qa",
                kind="k",
                summary="s",
                now=NOW,
            )
        with pytest.raises(ValueError, match="kind and summary"):
            bus.publish(
                conn, channel="chat", from_agent="a", to_agent="b", kind="", summary="s", now=NOW
            )
    assert event["channel"] == "chat"
    assert event["payload"] == {}


def test_poll_advances_the_cursor_only_when_asked(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        for index in range(3):
            bus.publish(
                conn,
                channel="ask",
                from_agent="ap-core",
                to_agent="ap-qa",
                kind="ask.new",
                summary=f"m{index}",
                now=NOW,
            )
        peek = bus.poll(conn, "ap-qa", now=NOW, advance_cursor=False)
        again = bus.poll(conn, "ap-qa", now=NOW, advance_cursor=False)
        read = bus.poll(conn, "ap-qa", now=NOW, advance_cursor=True)
        after = bus.poll(conn, "ap-qa", now=NOW)
    assert peek["unread_count"] == 3 and again["unread_count"] == 3
    assert read["cursor_seq"] == 3
    assert after["unread_count"] == 0


def test_self_events_are_excluded_unless_asked_and_aliases_receive(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        bus.publish(
            conn,
            channel="chat",
            from_agent="ap-qa",
            to_agent="ap-qa",
            kind="k",
            summary="self",
            now=NOW,
        )
        bus.publish(
            conn,
            channel="chat",
            from_agent="ap-core",
            to_agent="master",
            kind="k",
            summary="to alias",
            now=NOW,
        )
        default = bus.poll(conn, "ap-qa", now=NOW)
        with_self = bus.poll(conn, "ap-qa", now=NOW, include_self=True)
        via_alias = bus.poll(conn, "ap-qa", now=NOW, aliases=["master"])
    assert default["unread_count"] == 0
    assert with_self["unread_count"] == 1
    assert [e["summary"] for e in via_alias["events"]] == ["to alias"]


def test_poll_rejects_an_empty_agent(tmp_path: Path) -> None:
    with (
        write_connection(tmp_path) as conn,
        pytest.raises(ValueError, match="agent_id is required"),
    ):
        bus.poll(conn, "", now=NOW)
