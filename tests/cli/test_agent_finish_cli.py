"""``agent finish`` and ``agent reopen`` at the command line."""

from __future__ import annotations

import io
import json
import shlex
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli import listen
from agentplane.cli.main import main
from agentplane.services.checkpoints import write_checkpoint
from agentplane.services.talk import Talk
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents, events

_LONG_AGO = (datetime.now(UTC) - timedelta(days=30)).isoformat()


class _NoKnowledge:
    def note_changed(self, conn: object, **kwargs: Any) -> None:
        return None

    def propose(self, conn: object, **kwargs: Any) -> None:
        return None

    def accept_report(self, conn: object, **kwargs: Any) -> None:
        return None


class _Project:
    def __init__(self, root: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.repo = root / "demo"
        self.state = self.repo / ".agentplane"
        self.state.mkdir(parents=True)
        self.config = root / "config.toml"
        self.capsys = capsys
        with write_connection(self.state) as conn:
            for agent_id, tier in (("boss", "master"), ("dev", "worker")):
                agents.upsert_agent(
                    conn,
                    agent_id=agent_id,
                    role="coding",
                    tier=tier,
                    parent_agent=None,
                    runtime="cli",
                    session_ref=None,
                    status="idle",
                    owned_paths=[],
                    metadata={},
                    now=_LONG_AGO,
                )
        talk = Talk(self.state, knowledge=_NoKnowledge())
        order = str(talk.ask("boss", "dev", "look at it", kind="order")["thread_id"])
        talk.close(order, "boss")
        with write_connection(self.state) as conn:
            events.set_cursor(conn, "dev", events.latest_seq(conn), now=_LONG_AGO)

    def run(self, *argv: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
        code = main(["--config", str(self.config), *argv], env=env or {}, cwd=self.repo)
        captured = self.capsys.readouterr()
        return code, captured.out, captured.err

    def result(self, *argv: str) -> Any:
        code, out, err = self.run("--json", *argv)
        assert code == 0, err
        return json.loads(out.strip().splitlines()[-1])["result"]

    def finish(self) -> Any:
        return self.result("--as", "boss", "agent", "finish", "--id", "dev")

    def row(self, agent_id: str = "dev") -> dict[str, Any]:
        with read_connection(self.state) as conn:
            row = agents.get_agent(conn, agent_id)
        assert row is not None
        return row


@pytest.fixture
def project(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> _Project:
    return _Project(tmp_path, capsys)


def test_a_master_finishes_and_the_printed_undo_works(project: _Project) -> None:
    done = project.finish()

    assert done["agent_id"] == "dev" and done["handover"] == "finished without a handover"
    assert project.row()["status"] == "finished"

    program, *undo = shlex.split(done["undo"])

    assert program == "agentplane"
    assert project.result(*undo) == {"agent_id": "dev", "reopened_by": "boss"}
    assert project.row()["status"] == "idle"


def test_a_worker_is_refused(project: _Project) -> None:
    code, _, err = project.run("--as", "dev", "agent", "finish", "--id", "boss")

    assert code == 1 and "only a master or the human" in err


def test_a_refusal_says_why_and_the_human_needs_a_terminal(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, _, err = project.run("--as", "boss", "agent", "finish", "--id", "boss")
    assert code == 1 and "cannot finish boss: you cannot finish yourself" in err

    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    code, _, err = project.run("agent", "finish", "--id", "dev")
    assert code == 1 and "only a master or the human" in err

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    done = project.result("agent", "finish", "--id", "dev")
    assert done["finished_by"] == "human"
    assert done["undo"] == "agentplane agent reopen --id dev"


@pytest.mark.parametrize(
    "command",
    [
        ("--as", "dev", "sync"),
        ("agent", "register", "--id", "dev"),
        ("--as", "dev", "listen", "--timeout", "0.2"),
    ],
)
def test_the_agent_is_back_when_it_shows_up(project: _Project, command: tuple[str, ...]) -> None:
    project.finish()

    project.run(*command)

    assert project.row()["status"] == "idle"
    assert "finished" not in project.row()["metadata"]
    with read_connection(project.state) as conn:
        told = conn.execute("SELECT to_agent FROM events WHERE kind = 'agent.returned'").fetchall()
    assert [row["to_agent"] for row in told] == ["master"]


def test_an_editor_hook_does_not_bring_it_back(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.finish()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": "s"})))

    code, _, err = project.run("hook", "claude", "Stop", env={"AGENT_PLANE_AGENT_ID": "dev"})

    assert code == 0, err
    assert project.row()["status"] == "finished"


def test_a_running_listener_is_told_to_stop(project: _Project) -> None:
    write_checkpoint(root=project.repo, agent="dev", module="m", done=["all of it"])
    heard: list[tuple[int, str]] = []
    waiting = threading.Thread(
        target=lambda: heard.append(
            listen.run_listener(project.state, "dev", timeout_s=20, poll_s=0.05)
        )
    )
    waiting.start()
    pidfile = listen.listener_pid_path(project.state, "dev")
    for _ in range(200):
        if pidfile.is_file():
            break
        time.sleep(0.02)
    time.sleep(0.5)

    done = project.finish()
    waiting.join(timeout=30)

    assert done["handover"].endswith(".md")
    assert heard == [(3, "[LISTEN agent=dev] you are finished: stop here and start no listener")]
    assert project.row()["status"] == "finished"


def test_rows_written_before_this_change_need_no_upgrade(project: _Project) -> None:
    """The mark is kept in columns that were there already."""
    with write_connection(project.state) as conn:
        conn.execute("UPDATE agents SET metadata_json = '' WHERE agent_id = 'dev'")

    assert project.finish()["agent_id"] == "dev"
    assert project.row()["metadata"]["finished"]["by"] == "boss"
