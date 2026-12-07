"""Thread and message repositories on a real migrated database (storage/repositories/talk.py)."""

from __future__ import annotations

from pathlib import Path

from agentplane.storage.db import write_connection
from agentplane.storage.repositories import talk

NOW = "2026-12-06T10:00:00Z"


def _ask(
    conn: object,
    thread_id: str,
    *,
    frm: str = "ap-core",
    to: str = "ap-qa",
    deadline: str | None = None,
    kind: str = "ask",
    options: str = "[]",
) -> None:
    talk.insert_thread(
        conn,  # type: ignore[arg-type]
        thread_id=thread_id,
        kind=kind,
        from_agent=frm,
        to_agent=to,
        subject="subject",
        options_json=options,
        max_rounds=20,
        deadline_at=deadline,
        ref_id=None,
        now=NOW,
    )
    talk.insert_question(
        conn,  # type: ignore[arg-type]
        thread_id=thread_id,
        author=frm,
        status_line="working",
        body="hello",
        created_at=NOW,
    )


def test_insert_and_read_back_a_thread_with_options(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ask(conn, "ask_1", options='["ok", "no"]')
        row = talk.get_thread(conn, "ask_1")
        assert talk.get_thread(conn, "missing") is None
    assert row is not None
    assert row["status"] == "open"
    assert row["options"] == ["ok", "no"]
    assert row["rounds"] == 0


def test_bad_options_json_falls_back_to_empty_list(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ask(conn, "ask_1")
        conn.execute("UPDATE threads SET options_json = 'not json' WHERE thread_id = 'ask_1'")
        row = talk.get_thread(conn, "ask_1")
    assert row is not None and row["options"] == []


def test_messages_are_ordered_and_filtered_by_cursor(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ask(conn, "ask_1")
        talk.insert_reply(
            conn,
            thread_id="ask_1",
            author="ap-qa",
            status_line="done",
            body="yes",
            choice="ok",
            created_at=NOW,
            eta_at=None,
        )
        all_msgs = talk.messages_after(conn, "ask_1")
        after_first = talk.messages_after(conn, "ask_1", after_msg_id=all_msgs[0]["msg_id"])
        assert [m["role"] for m in all_msgs] == ["question", "reply"]
        assert [m["role"] for m in after_first] == ["reply"]
        assert talk.last_author(conn, "ask_1") == "ap-qa"
        assert talk.max_msg_id(conn, "ask_1") == all_msgs[-1]["msg_id"]
        assert talk.has_message_by(conn, "ask_1", "ap-core") is True
        assert talk.has_message_by(conn, "ask_1", "nobody") is False


def test_escalate_only_changes_open_threads(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ask(conn, "ask_1")
        assert talk.escalate_if_open(conn, "ask_1", now=NOW) is True
        assert talk.escalate_if_open(conn, "ask_1", now=NOW) is False
        row = talk.get_thread(conn, "ask_1")
    assert row is not None and row["status"] == "escalated"


def test_close_then_reopen_with_new_limits(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ask(conn, "ask_1")
        talk.close_thread(conn, "ask_1", decision="ok", now=NOW)
        closed = talk.get_thread(conn, "ask_1")
        talk.reopen_thread(conn, "ask_1", max_rounds=5, deadline_at="2026-12-07T00:00:00Z", now=NOW)
        reopened = talk.get_thread(conn, "ask_1")
    assert closed is not None and closed["status"] == "closed" and closed["decision"] == "ok"
    assert reopened is not None and reopened["status"] == "open"
    assert reopened["max_rounds"] == 5


def test_eta_set_and_clear(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ask(conn, "ask_1")
        talk.set_eta(conn, "ask_1", eta_at="2026-12-06T11:00:00Z", eta_by="ap-qa")
        talk.set_nudged_eta(conn, "ask_1")
        talk.clear_eta(conn, "ask_1")
        row = conn.execute(
            "SELECT eta_at, eta_by, nudged_eta FROM threads WHERE thread_id='ask_1'"
        ).fetchone()
    assert (row["eta_at"], row["eta_by"], row["nudged_eta"]) == (None, None, 1)


def test_deadline_query_finds_only_overdue_open_threads(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ask(conn, "late", deadline="2026-12-06T09:00:00Z")
        _ask(conn, "later", deadline="2026-12-08T00:00:00Z")
        overdue = talk.open_threads_past_deadline(conn, now="2026-12-06T10:00:00Z")
    assert [t["thread_id"] for t in overdue] == ["late"]


def test_views_for_an_agent(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ask(conn, "ask_1", frm="ap-core", to="ap-qa")
        _ask(conn, "order_1", frm="dev-mcp-agent-1", to="ap-core", kind="order")
        waiting = [t["thread_id"] for t in talk.waiting_threads(conn, "ap-qa")]
        inbox = [t["thread_id"] for t in talk.inbox_threads(conn, "ap-qa")]
        orders = talk.open_orders_to(conn, "ap-core")
        asks = talk.open_asks_to(conn, "ap-qa")
    assert waiting == ["ask_1"]
    assert inbox == ["ask_1"]
    assert orders == 1
    assert asks == 1


def test_list_filters_combine(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ask(conn, "ask_1", frm="ap-core", to="ap-qa")
        _ask(conn, "order_1", frm="ap-core", to="ap-architect", kind="order")
        by_agent = talk.list_threads(conn, agent_id="ap-core", status=None, kind=None, limit=50)
        by_kind = talk.list_threads(conn, agent_id=None, status="open", kind="order", limit=50)
        capped = talk.list_threads(conn, agent_id=None, status=None, kind=None, limit=0)
    assert {t["thread_id"] for t in by_agent} == {"ask_1", "order_1"}
    assert [t["thread_id"] for t in by_kind] == ["order_1"]
    assert len(capped) == 1
