"""``wake_set``, the one rule for what wakes an agent, and the record of what a chat was told."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli import listen
from agentplane.cli.main import main
from agentplane.services import bus
from agentplane.services.clock import iso, utc_now
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import events as events_repo

ME = "dev"


class _Board:
    """A fresh project with a master ``lead``, a worker ``peer`` and the agent under test."""

    def __init__(self, root: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self._repo = root / "repo"
        self.state = self._repo / ".agentplane"
        self.state.mkdir(parents=True)
        self._config = str(root / "config.toml")
        self._capsys = capsys
        for agent in ("lead", "peer", ME):
            self.run(agent, "agent", "register", "--id", agent, "--role", "coding")
            self.read(agent)
        with write_connection(self.state) as conn:
            agents_repo.set_tier(conn, "lead", "master")

    def run(self, actor: str, *argv: str) -> Any:
        args = ["--json", "--config", self._config, "--as", actor, *argv]
        rc = main(args, env={}, cwd=self._repo)
        captured = self._capsys.readouterr()
        assert rc == 0, captured.err
        return json.loads(captured.out.strip().splitlines()[-1])["result"]

    def read(self, agent: str) -> None:
        self.run(agent, "sync", "--advance")

    def publish(
        self,
        kind: str,
        channel: str,
        *,
        to: str = ME,
        sender: str = "lead",
        payload: dict[str, Any] | None = None,
        task_id: str | None = None,
    ) -> None:
        with write_connection(self.state) as conn:
            bus.publish(
                conn,
                channel=channel,
                from_agent=sender,
                to_agent=to,
                kind=kind,
                summary="text",
                now=iso(utc_now()),
                payload=payload,
                task_id=task_id,
            )

    def ask(self, sender: str, to: str, *extra: str) -> str:
        return str(self.run(sender, "ask", "--to", to, "--question", "ready?", *extra)["thread_id"])


Act = Callable[[_Board], None]


def _publish(kind: str, channel: str, **more: Any) -> Act:
    return lambda board: board.publish(kind, channel, **more)


def _wake_all(sender: str) -> Act:
    return _publish("note.info", "chat", to="all", sender=sender, payload={"wake": True})


def _answer(status: str) -> Act:
    def act(board: _Board) -> None:
        thread = board.ask(ME, "peer")
        board.read(ME)
        eta = ["--eta", "5"] if status == "working" else []
        board.run("peer", "reply", "--thread", thread, "--status", status, "--body", "x", *eta)

    return act


def _read_but_unanswered(board: _Board) -> None:
    board.ask("peer", ME)
    board.read(ME)


def _answered_and_closed(board: _Board) -> None:
    _answer("answered")(board)
    board.read(ME)
    board.run(ME, "thread", "close", "--answered")


def _blocked_task(board: _Board) -> None:
    task = board.run("lead", "task", "create", "--title", "job", "--for-you", "A test.")
    board.run("lead", "task", "assign", "--id", task["task_id"], "--assignee", ME)
    board.read(ME)
    board.publish("task.blocked", "task", to="all", task_id=task["task_id"])


def _ticket(board: _Board) -> None:
    out = board.run(
        "lead",
        "ticket",
        "report",
        "--title",
        "bug",
        "--severity",
        "minor",
        "--body",
        "b",
        "--module",
        "none",
        "--evidence",
        "log line 1",
    )
    ticket = out["ticket_id"]
    board.run(
        "lead", "ticket", "triage", "--id", ticket, "--root-cause", "x", "--acceptance", "works"
    )
    board.run("lead", "ticket", "assign", "--id", ticket, "--owner", ME)


EVENTS: list[tuple[str, Act, bool]] = [
    ("nothing happened", lambda board: None, False),
    ("a question to me", lambda board: board.ask("peer", ME) and None, True),
    ("an order to me", lambda board: board.ask("lead", ME, "--order") and None, True),
    ("final answer to my question", _answer("answered"), True),
    ("'working' answer to my question", _answer("working"), True),
    ("question I read but did not answer", _read_but_unanswered, True),
    ("question answered and closed", _answered_and_closed, False),
    ("a plain note to me", _publish("note.info", "chat"), False),
    ("task assigned to me", _publish("task.assigned", "task"), True),
    ("gate approved", _publish("gate.approved", "gate"), True),
    ("review recorded", _publish("review.recorded", "review"), True),
    ("knowledge to check", _publish("knowledge.candidate", "knowledge"), True),
    ("ticket assigned to me", _ticket, True),
    ("alert about me", _publish("alert.raised", "alert"), True),
    (
        "alert kept for the summary",
        _publish("alert.raised", "alert", payload={"summarised": True}),
        False,
    ),
    ("my task is blocked, sent to all", _blocked_task, True),
    ("human wakes everyone", _wake_all("human"), True),
    ("master wakes everyone", _wake_all("lead"), True),
    ("worker tries to wake everyone", _wake_all("peer"), False),
    ("nudge from the controller", _publish("controller.nudge", "alert"), True),
    ("task done, sent to all", _publish("task.done", "gate", to="all", sender="human"), False),
    ("news to all, no wake", _publish("note.info", "chat", to="all", sender="human"), False),
]


@pytest.mark.parametrize(
    ("act", "wakes"), [(act, wakes) for _, act, wakes in EVENTS], ids=[n for n, _, _ in EVENTS]
)
def test_wake_set_and_listen_agree_with_the_table(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], act: Act, wakes: bool
) -> None:
    board = _Board(tmp_path, capsys)
    act(board)
    capsys.readouterr()

    with read_connection(board.state) as conn:
        found = listen.wake_set(conn, ME, now=iso(utc_now()))
    code, message = listen.run_listener(board.state, ME, timeout_s=0.1, poll_s=0.02)

    assert bool(found.events or found.inbox) is wakes
    assert code == (0 if wakes else 2), message
    assert not listen.told_path(board.state, ME).exists()


def test_wake_set_reads_only_and_skips_what_the_same_wait_has_seen(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    board = _Board(tmp_path, capsys)
    board.publish("task.assigned", "task")
    now = iso(utc_now())

    with read_connection(board.state) as conn:
        before = events_repo.get_cursor(conn, ME)
        first = listen.wake_set(conn, ME, now=now)
        again = listen.wake_set(conn, ME, now=now)
        later = listen.wake_set(conn, ME, now=now, seen_seq=first.seen_seq)
        after = events_repo.get_cursor(conn, ME)

    assert [event["kind"] for event in first.events] == ["task.assigned"]
    assert again == first
    assert later.events == []
    assert after == before


def test_a_chat_reads_back_what_it_was_told_and_another_chat_reads_nothing(tmp_path: Path) -> None:
    told = listen.Told(12, {"ask:ask_1:reply": 2})

    listen.write_told(tmp_path, ME, "chat-a", told)

    assert listen.read_told(tmp_path, ME, "chat-a") == told
    assert listen.read_told(tmp_path, ME, "chat-b") == listen.Told(0, {})
    assert listen.read_told(tmp_path, "peer", "chat-a") == listen.Told(0, {})


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not json",
        b"\xff\xfe",
        b"[]",
        b'{"chat": "chat-a"}',
        b'{"chat": "chat-a", "seq": "x", "items": {}}',
        b'{"chat": "chat-a", "seq": Infinity, "items": {}}',
        b'{"chat": "chat-a", "seq": 1, "items": []}',
        b'{"chat": "chat-a", "seq": 1, "items": {"a": null}}',
    ],
)
def test_a_broken_record_reads_as_nothing(tmp_path: Path, content: bytes) -> None:
    path = listen.told_path(tmp_path, ME)
    path.parent.mkdir(parents=True)
    path.write_bytes(content)

    assert listen.read_told(tmp_path, ME, "chat-a") == listen.Told(0, {})


def test_a_write_that_fails_keeps_the_old_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = listen.Told(3, {})
    listen.write_told(tmp_path, ME, "chat-a", old)

    def half_written(_record: object, fh: Any) -> None:
        fh.write('{"chat": ')
        raise OSError("disk full")

    monkeypatch.setattr(listen.json, "dump", half_written)
    with pytest.raises(OSError, match="disk full"):
        listen.write_told(tmp_path, ME, "chat-a", listen.Told(9, {}))

    assert listen.read_told(tmp_path, ME, "chat-a") == old
    assert [path.name for path in listen.told_path(tmp_path, ME).parent.iterdir()] == [f"{ME}.told"]
