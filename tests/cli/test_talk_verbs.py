"""``agentplane thread extend`` and ``agentplane bus poll|recent``."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.listen import run_listener
from agentplane.cli.main import main


@pytest.fixture
def run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Any:
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    cfg = str(tmp_path / "config.toml")

    def _run(actor: str, *argv: str) -> tuple[int, Any]:
        identity = ["--as", actor] if actor else []
        rc = main(["--json", "--config", cfg, *identity, *argv], env={}, cwd=repo)
        captured = capsys.readouterr()
        body = json.loads((captured.out if rc == 0 else captured.err).strip().splitlines()[-1])
        return rc, body["result"] if rc == 0 else body["error"]

    return _run


def _publish(run: Any, summary: str) -> None:
    rc, out = run("a", "bus", "publish", "--to", "b", "--kind", "chat.note", "--summary", summary)
    assert rc == 0, out


def test_poll_and_recent(run: Any) -> None:
    assert run("b", "bus", "poll")[1]["events"] == []
    assert run("", "bus", "recent")[1] == []
    for summary in ("one", "two", "three"):
        _publish(run, summary)

    recent = run("", "bus", "recent", "--limit", "2")[1]
    assert [e["summary"] for e in recent] == ["two", "three"]

    assert run("b", "bus", "poll")[1]["unread_count"] == 3
    assert run("b", "bus", "poll", "--advance")[1]["unread_count"] == 3
    assert run("b", "bus", "poll", "--channel", "chat")[1]["unread_count"] == 0
    assert run("b", "bus", "poll", "--since", "0", "--limit", "1")[1]["events"][0]["seq"] == 1


def test_thread_extend_is_for_a_master_or_a_human_at_a_terminal(
    run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    for agent in ("a", "b"):
        assert run("", "agent", "register", "--id", agent)[0] == 0
    # Only the human may grant rights: these run as at an interactive terminal.
    with monkeypatch.context() as patch:
        patch.setattr(sys.stdin, "isatty", lambda: True)
        assert run("", "settings", "set", "master_address", "master")[0] == 0
        assert run("", "agent", "register", "--id", "master", "--tier", "master")[0] == 0
    rc, thread = run("a", "ask", "--to", "b", "--question", "ready?")
    assert rc == 0, thread
    tid = thread["thread_id"]

    rc, err = run("a", "thread", "extend", "--id", tid)
    assert rc == 1
    assert "only a master" in err["message"]
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    for argv in (("thread", "extend", "--id", tid), ("bus", "poll", "--advance")):
        assert run("human", *argv)[1]["code"] == "forbidden"

    rc, extended = run("master", "thread", "extend", "--id", tid, "--rounds", "5")
    assert rc == 0, extended
    assert extended["max_rounds"] == thread["max_rounds"] + 5


def test_listen_times_out_when_the_only_open_work_is_an_acknowledged_thread(
    run: Any, tmp_path: Path
) -> None:
    state = tmp_path / "repo" / ".agentplane"
    for agent in ("a", "b"):
        assert run(agent, "agent", "register", "--id", agent, "--role", "coding")[0] == 0
    assert run("a", "ask", "--to", "b", "--question", "ready?")[0] == 0
    thread = run_listener(state, "b", timeout_s=0.1, poll_s=0.05)
    assert thread[0] == 0
    tid = next(iter(run("b", "thread", "list")[1]))["thread_id"]
    for actor, status in (("b", "working"), ("a", "working")):
        reply = run(
            actor, "reply", "--thread", tid, "--status", status, "--body", "x", "--eta", "9"
        )
        assert reply[0] == 0, reply
    assert run("b", "sync", "--advance")[0] == 0
    assert run_listener(state, "b", timeout_s=0.1, poll_s=0.05)[0] == 2
