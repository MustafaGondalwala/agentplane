"""A goal goes to done when a master and a worker run only the commands printed to them."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.join import build_join_prompt
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection

_SPAN = re.compile(r"`(agentplane [^`]+)`")
_M, _W = "master-1", "worker-1"
_VALUES = {
    "title": "Add a greeting",
    "steps": "app.py: add greet(), returns hello, check: python app.py",
    "step": "app.py: add greet(); check: python app.py",
    "file": "app.py",
    "check": "python app.py",
    "summary": "add a greet function",
    "tests": "python app.py passed",
    "reason": "nothing new",
    "minutes": "5",
    "plan": "do it",
    "answer": "done",
    "question": "which file",
}


class _Plane:
    def __init__(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.repo = tmp_path / "repo"
        (self.repo / ".agentplane").mkdir(parents=True)
        with write_connection(self.repo / ".agentplane"):
            pass
        self.config = tmp_path / "config.toml"
        add_project(self.repo, project_id="demo", name="Demo", config_path=self.config)
        self.capsys = capsys
        self.monkeypatch = monkeypatch
        self.task = ""
        self.thread = ""

    def run(self, command: str, *, text: bool = False) -> tuple[int, str]:
        values = {**_VALUES, "task": self.task, "id": self.thread, "agent": _W}
        for name, value in values.items():
            command = command.replace(f"<{name}>", value)
        assert not re.search(r"<\w+>", command), f"unfilled placeholder: {command}"
        argv = shlex.split(command)[1:]
        if "listen" in argv:
            argv += ["--timeout", "0.1"]
        human = "grant" in argv
        with self.monkeypatch.context() as patch:
            if human:
                patch.setattr("sys.stdin.isatty", lambda: True)
            flags = [] if text else ["--json"]
            rc = main([*flags, "--config", str(self.config), *argv], env={}, cwd=self.repo)
        captured = self.capsys.readouterr()
        assert rc in (0, 2), f"{command}: exit {rc}: {captured.err or captured.out}"
        return rc, captured.out

    def result(self, command: str) -> Any:
        return json.loads(self.run(command)[1])["result"]

    def next(self, lines: list[str], agent: str, verb: str) -> str:
        """The command of the ``next:`` line that tells ``agent`` to run ``verb``."""
        found = [
            command
            for line in lines
            for command in _SPAN.findall(line)
            if command.startswith(f"agentplane --as {agent} {verb}")
        ]
        assert found, f"no next: line tells {agent} to run {verb!r}: {lines}"
        return found[0]

    def wake(self, agent: str) -> list[str]:
        rc, out = self.run(f"agentplane --as {agent} listen")
        assert rc == 0, out
        lines = str(json.loads(out)["result"]).splitlines()
        synced = self.result(self.next(lines, agent, "sync --advance"))
        return [*lines, *synced.get("next", [])]

    def approve(self, gate_type: str) -> None:
        """The human's decision, as the dashboard records it."""
        engine = WorkflowEngine(self.repo / ".agentplane")
        [gate] = engine.pending_gates(gate_type=gate_type)
        engine.decide_gate(gate["gate_id"], decision="approved")


def test_two_chats_finish_a_task_using_only_printed_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    plane = _Plane(tmp_path, capsys, monkeypatch)
    master = _SPAN.findall(build_join_prompt(project_id="demo", role="master"))
    worker = _SPAN.findall(build_join_prompt(project_id="demo", role="coding", agent_id=_W))

    def printed(commands: list[str], start: str) -> str:
        return next(c for c in commands if start in c)

    plane.run(printed(worker, "agent register"))
    plane.run(printed(master, "agent register"))
    plane.run(printed(master, "agent grant"))
    plane.run(printed(master, "agent list"))
    plane.run(next(c for c in master if c.startswith("agentplane join")))

    created = plane.result(printed(master, "task create"))
    plane.task = created["task_id"]
    plane.next(created["next"], _M, "task assign")
    assigned = plane.result(printed(master, "task assign"))
    order = plane.result(plane.next(assigned["next"], _M, "ask --to worker-1 --order"))
    plane.thread = order["thread_id"]

    woken = plane.wake(_W)
    plane.result(plane.next(woken, _W, "reply"))
    plane.run(plane.next(woken, _W, "task show"))
    planned = plane.result(plane.next(woken, _W, "task submit-plan"))
    plane.run(plane.next(planned["next"], _W, "listen"))

    woken = plane.wake(_M)
    plane.run(plane.next(woken, _M, "task show"))
    assert any("approve Gate 1" in line for line in woken)
    plane.approve("plan_approval")

    woken = plane.wake(_W)
    handed = plane.result(plane.next(woken, _W, "task submit-work"))
    plane.result(plane.next(handed["next"], _W, "reply"))

    woken = plane.wake(_M)
    plane.run(plane.next(woken, _M, "thread close"))
    reviewed = plane.result(plane.next(woken, _M, "task submit-review"))
    tested = plane.result(plane.next(reviewed["next"], _M, "task submit-qa"))
    assert any("approve Gate 2" in line for line in tested["next"])
    plane.approve("final_go_ahead")

    assert any("is done. Tell the human" in line for line in plane.wake(_M))


def test_every_command_in_both_playbooks_runs_as_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    plane = _Plane(tmp_path, capsys, monkeypatch)
    master = _SPAN.findall(build_join_prompt(project_id="demo", role="master"))
    worker = _SPAN.findall(build_join_prompt(project_id="demo", role="coding", agent_id=_W))
    ran = [c for c in worker if "agent register" in c] + [c for c in master if " grant " in c]
    ran.insert(1, next(c for c in master if "agent register" in c))
    for command in ran:
        plane.run(command)
    ran.append(next(c for c in master if "task create" in c))
    plane.task = plane.result(ran[-1])["task_id"]

    # State-changing order: the master's commands up to assignment, then the worker's.
    order = ["agent list", "agentplane join", "task assign", "task show", "submit-plan"]
    for start in order:
        for command in (c for c in [*master, *worker] if start in c):
            if "task show" in command or command not in ran:
                plane.run(command)
                ran.append(command)
    plane.approve("plan_approval")
    for start in ("submit-work", "submit-review", "submit-qa"):
        for command in (c for c in [*worker, *master] if start in c):
            plane.run(command)
            ran.append(command)

    # The message commands are covered by test_join_commands.
    messages = (" listen", " sync", " reply", " ask", " thread")
    assert {c for c in [*master, *worker] if not any(m in c for m in messages)} <= set(ran)


def test_a_refused_plan_says_what_to_do_next(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    plane = _Plane(tmp_path, capsys, monkeypatch)
    for agent in (_M, _W):
        plane.run(f"agentplane --as {agent} agent register --id {agent}")
    plane.run(f"agentplane agent grant {_M} --tier master")
    plane.task = plane.result(f"agentplane --as {_M} task create --title t")["task_id"]
    plane.run(f"agentplane --as {_M} task assign --id <task> --assignee {_W}")

    argv = ["--as", _W, "task", "submit-plan", "--id", plane.task, "--summary", "short"]
    rc = main(["--config", str(plane.config), *argv], env={}, cwd=plane.repo)

    assert rc == 1
    assert "next: fix these" in capsys.readouterr().err
    _rc, out = plane.run(f"agentplane --as {_W} sync", text=True)
    assert f"next: [you, {_W}] read the task" in out


def test_a_question_is_answered_and_an_order_acknowledged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    plane = _Plane(tmp_path, capsys, monkeypatch)
    for agent in (_M, _W):
        plane.run(f"agentplane --as {agent} agent register --id {agent}")
    asked = plane.result(f'agentplane --as {_W} ask --to {_M} --question "which file"')
    plane.thread = asked["thread_id"]

    answer = plane.next(plane.wake(_M), _M, "reply")
    assert "--status answered" in answer
    answered = plane.result(answer)

    plane.run(plane.next(answered["next"], _W, "thread close"))
