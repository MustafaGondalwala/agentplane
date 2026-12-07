"""Event log and cursors on a real migrated database (storage/repositories/events.py)."""

from __future__ import annotations

from pathlib import Path

from agentplane.storage.db import write_connection
from agentplane.storage.repositories import events


def _send(
    conn: object,
    *,
    to: str,
    frm: str = "ap-core",
    channel: str = "ask",
    kind: str = "ask.new",
    task_id: str | None = None,
    payload: dict[str, object] | None = None,
) -> int:
    return events.insert_event(
        conn,  # type: ignore[arg-type]
        ts="2026-12-06T10:00:00Z",
        channel=channel,
        from_agent=frm,
        to_agent=to,
        kind=kind,
        summary="s",
        task_id=task_id,
        payload=payload or {},
    )


def test_insert_returns_increasing_sequence_numbers(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        first = _send(conn, to="ap-qa")
        second = _send(conn, to="ap-qa")
        assert (first, second) == (1, 2)
        assert events.latest_seq(conn) == 2


def test_payload_round_trips_and_bad_json_is_kept_raw(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _send(conn, to="ap-qa", payload={"pr": 13, "name": "héllo"})
        unread, rows = events.poll_events(
            conn,
            from_seq=0,
            addresses=["ap-qa"],
            exclude_sender=None,
            channels=[],
            task_id=None,
            limit=10,
        )
        conn.execute("UPDATE events SET payload_json = 'not json' WHERE seq = 1")
        _, raw_rows = events.poll_events(
            conn,
            from_seq=0,
            addresses=["ap-qa"],
            exclude_sender=None,
            channels=[],
            task_id=None,
            limit=10,
        )
    assert unread == 1
    assert rows[0]["payload"] == {"pr": 13, "name": "héllo"}
    assert raw_rows[0]["payload"] == {"raw": "not json"}


def test_poll_filters_by_address_sender_channel_and_task(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _send(conn, to="ap-qa", frm="ap-core", channel="ask", task_id="t1")
        _send(conn, to="ap-qa", frm="ap-qa", channel="ask", task_id="t1")
        _send(conn, to="all", frm="human", channel="goal", kind="goal.created")
        _send(conn, to="ap-architect", frm="ap-core", channel="ask")

        def ids(**kw: object) -> list[int]:
            base: dict[str, object] = {
                "from_seq": 0,
                "addresses": ["ap-qa"],
                "exclude_sender": None,
                "channels": [],
                "task_id": None,
                "limit": 50,
            }
            base.update(kw)
            _, rows = events.poll_events(conn, **base)  # type: ignore[arg-type]
            return [int(r["seq"]) for r in rows]

        assert ids() == [1, 2]
        assert ids(exclude_sender="ap-qa") == [1]
        assert ids(addresses=["ap-qa", "all"]) == [1, 2, 3]
        assert ids(channels=["goal"], addresses=["ap-qa", "all"]) == [3]
        assert ids(task_id="t1") == [1, 2]


def test_limit_caps_rows_but_unread_count_is_the_full_count(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        for _ in range(5):
            _send(conn, to="ap-qa")
        unread, rows = events.poll_events(
            conn,
            from_seq=0,
            addresses=["ap-qa"],
            exclude_sender=None,
            channels=[],
            task_id=None,
            limit=2,
        )
    assert unread == 5
    assert len(rows) == 2


def test_cursor_never_moves_backwards(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert events.get_cursor(conn, "ap-qa") == 0
        assert events.set_cursor(conn, "ap-qa", 7, now="t1") == 7
        assert events.set_cursor(conn, "ap-qa", 3, now="t2") == 7
        assert events.get_cursor(conn, "ap-qa") == 7


def test_limit_is_clamped_to_at_least_one(tmp_path: Path) -> None:
    # Matches the origin bus: limit 0 and negative limits clamp to 1, never to zero or all rows.
    with write_connection(tmp_path) as conn:
        for _ in range(3):
            _send(conn, to="ap-qa")
        for limit in (0, -1):
            _, rows = events.poll_events(
                conn,
                from_seq=0,
                addresses=["ap-qa"],
                exclude_sender=None,
                channels=[],
                task_id=None,
                limit=limit,
            )
            assert len(rows) == 1, f"limit {limit} returned {len(rows)} rows"
