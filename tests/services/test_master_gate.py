"""The master approves a real task in a real repository, or the gate stays with the human."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import master_gate
from agentplane.services.pulls import PullService
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents, events, settings
from agentplane.storage.repositories import workflow as repo
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

NOW = "2026-12-06T10:00:00+00:00"


def _git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@t.local", "-c", "commit.gpgsign=false"]
    command = ["git", "-C", str(root), *identity, *args]
    done = subprocess.run(command, check=True, capture_output=True, text=True)  # noqa: S603
    return done.stdout.strip()


class Project:
    """A repository with an ``origin``, one task and the four agents around it."""

    def __init__(self, base: Path) -> None:
        self.remote = base / "origin.git"
        self.root = base / "work"
        self.state = self.root / ".agentplane"
        _git(base, "init", "-q", "--bare", "-b", "main", str(self.remote))
        _git(base, "clone", "-q", str(self.remote), str(self.root))
        _git(self.root, "checkout", "-q", "-b", "main")
        _git(self.root, "config", "user.name", "t")
        _git(self.root, "config", "user.email", "t@t.local")
        self.write("src/app/a.py", "one\n")
        self.write(".gitignore", ".agentplane/\n")
        self.commit("start")
        _git(self.root, "push", "-q", "-u", "origin", "main")
        self.state.mkdir()
        with write_connection(self.state) as conn:
            for name, tier in (("boss", "master"), ("worker", "worker"), ("critic", "worker")):
                self._agent(conn, name, tier)
            self._agent(conn, "tester", "worker")
            settings.set_setting(conn, "master.permission", "approve", now=NOW)
        self.wf = WorkflowEngine(self.state)
        self.pulls = PullService(self.state)

    @staticmethod
    def _agent(conn: Any, name: str, tier: str) -> None:
        agents.upsert_agent(
            conn,
            agent_id=name,
            role="coding",
            tier=tier,
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=NOW,
        )

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, message: str) -> str:
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", message)
        return _git(self.root, "rev-parse", "HEAD")

    def publish(self, head: str) -> None:
        """What the host does for a pull request: keep its head under its number."""
        _git(self.root, "push", "-q", "-f", "origin", f"{head}:refs/pull/1/head")

    def plan(self, files: list[str]) -> str:
        task = self.wf.create_task("Change a", "d", for_you=FOR_YOU, created_by="boss")
        task_id = str(task["task_id"])
        self.wf.assign_task(
            task_id, "worker", reviewer="critic", qa_agent="tester", assigned_by="boss"
        )
        planned = self.wf.submit_plan(
            task_id,
            "worker",
            summary="change the one file",
            steps=["change it"],
            inputs=["src/app/a.py"],
            outputs=["src/app/a.py"],
            test_plan=["the tests pass"],
            files_to_touch=files,
            risks=plain_risks(),
            parts=plain_parts(),
        )
        assert planned["gate"] is not None, planned["validation"]
        return task_id

    def hand_in(self, task_id: str, *, tested_by_hand: str = "tester") -> str:
        _git(self.root, "checkout", "-q", "-b", "feat")
        self.write("src/app/a.py", "one\ntwo\n")
        head = self.commit("change")
        self.publish(head)
        self.wf.submit_work(
            task_id,
            "worker",
            summary="done",
            changed_files=["src/app/a.py"],
            test_summary="pytest: 1 passed",
            knowledge={"candidates": [], "none_reason": "Nothing new.", "used": []},
        )
        self.pulls.link(task_id, 1, by="worker", head_sha=head, state="ready")
        for who, kind in (("critic", "code_review"), (tested_by_hand, "qa_test")):
            self.wf.submit_review(
                task_id, who, kind=kind, verdict="pass", summary="ran it", head_sha=head
            )
        self.pulls.link(task_id, 1, by="tester", ci="pass")
        return head

    def gates(self, task_id: str) -> list[dict[str, Any]]:
        with read_connection(self.state) as conn:
            return repo.gates_for_task(conn, task_id)

    def task(self, task_id: str) -> dict[str, Any]:
        with read_connection(self.state) as conn:
            found = repo.get_task(conn, task_id)
        assert found is not None
        return found


def install_open_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do\n'
        '  if [ "$a" = "state" ] || [ "$a" = ".state" ]; then echo OPEN; exit 0; fi\n'
        '  if [ "$a" = "baseRefName" ] || [ "$a" = ".baseRefName" ]; then echo main; exit 0; fi\n'
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    install_open_gh(tmp_path, monkeypatch)
    return Project(tmp_path)


def test_both_gates_are_recorded_as_the_masters(project: Project) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    assert project.task(task_id)["state"] == "in_progress"

    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")

    assert project.task(task_id)["state"] == "done"
    first, second = project.gates(task_id)
    assert [first["decided_by"], second["decided_by"]] == ["boss", "boss"]
    assert second["payload"]["head_sha"] == head


def test_the_permission_switched_off_between_check_and_decision_stops_it(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    measure = master_gate._measure

    def then_switch_off(*args: Any, **kwargs: Any) -> Any:
        found = measure(*args, **kwargs)
        with write_connection(project.state) as conn:
            settings.set_setting(conn, "master.permission", "off", now=NOW)
        return found

    monkeypatch.setattr(master_gate, "_measure", then_switch_off)

    with pytest.raises(ValueError, match="permission is off"):
        master_gate.approve(project.wf, task_id, "boss")
    assert project.gates(task_id)[0]["status"] == "pending"


def test_a_head_that_moved_on_the_remote_keeps_the_gate(project: Project) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    project.hand_in(task_id)
    project.write("src/app/a.py", "one\ntwo\nmore\n")
    project.publish(project.commit("pushed after the test"))

    with pytest.raises(ValueError, match="could not be confirmed"):
        master_gate.approve(project.wf, task_id, "boss")
    assert project.gates(task_id)[-1]["status"] == "pending"


def test_an_unplanned_file_in_the_tested_commit_is_big(project: Project) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    project.write("src/app/test_extra.py", "x\n" * 500)
    later = project.commit("after the hand-in")
    project.publish(later)
    project.pulls.link(task_id, 1, by="tester", head_sha=later, ci="pass")

    gate = project.gates(task_id)[-1]
    found = master_gate.refusals_for(project.state, gate, "boss", ask_remote=True)

    assert any("test_extra.py is not in the approved plan" in line for line in found), found
    assert head != later


def test_a_plan_that_names_a_protected_file_stays_with_the_human(project: Project) -> None:
    task_id = project.plan(["pyproject.toml"])

    with pytest.raises(ValueError, match=r"pyproject\.toml is a dependency"):
        master_gate.approve(project.wf, task_id, "boss")


def test_send_back_returns_a_plan_and_then_a_result(project: Project) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    plan_gate = project.gates(task_id)[0]["gate_id"]
    master_gate.send_back(project.wf, plan_gate, "not this way")
    assert project.task(task_id)["state"] == "planning"
    with pytest.raises(ValueError, match="still stands"):
        master_gate.send_back(project.wf, plan_gate, "again")


def test_a_sent_back_result_is_work_again_unless_merged(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    with read_connection(project.state) as conn:
        did = master_gate.master_did(conn, [project.task(task_id)], now=project.wf._clock())
    assert [item["what"] for item in did] == ["result", "plan"]

    _git(project.root, "push", "-q", "origin", f"{head}:main")
    _git(project.root, "fetch", "-q")
    project.pulls.mark_merged(task_id, 1, by="boss")
    with read_connection(project.state) as conn:
        listed = master_gate.master_did(conn, [project.task(task_id)], now=project.wf._clock())
    assert next(item for item in listed if item["what"] == "result")["can_send_back"] is False
    assert next(item for item in listed if item["what"] == "merge")["can_send_back"] is True
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        '  echo "$@" | grep -q -- "--draft" || exit 1\n'
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    sent = master_gate.send_back(project.wf, gate_id, "late")
    assert sent["revert"]["url"] == "https://example.test/pull/2"
    assert project.task(task_id)["state"] == "done"
    _git(project.root, "fetch", "-q", "origin")
    assert _git(project.root, "rev-parse", "origin/main") == head
    with read_connection(project.state) as conn:
        did = master_gate.master_did(conn, [project.task(task_id)], now=project.wf._clock())
    merge = next(item for item in did if item["what"] == "merge")
    result = next(item for item in did if item["what"] == "result")
    assert merge["reviewed_by"] == "critic"
    assert merge["tested_by"] == "tester"
    assert merge["can_send_back"] is False
    assert result["can_send_back"] is False


def test_a_failed_revert_records_nothing(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    _git(project.root, "push", "-q", "origin", f"{head}:main")
    _git(project.root, "fetch", "-q")
    project.pulls.mark_merged(task_id, 1, by="boss")
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    with pytest.raises(ValueError, match="Nothing was recorded"):
        master_gate.send_back(project.wf, gate_id, "late")
    gate = project.gates(task_id)[-1]
    assert not (gate["payload"] or {}).get("sent_back")
    assert project.task(task_id)["state"] == "done"


def test_a_result_not_yet_merged_can_be_sent_back(project: Project) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")

    master_gate.send_back(project.wf, project.gates(task_id)[-1]["gate_id"], "check again")

    assert project.task(task_id)["state"] == "in_progress"


def test_a_human_approval_the_master_merged_can_be_sent_back(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentplane.services.merge import MergeService

    task_id = project.plan(["src/app/a.py"])
    project.wf.decide_gate(project.gates(task_id)[0]["gate_id"], decision="approved")
    head = project.hand_in(task_id)
    project.pulls.verdict(task_id, 1, verdict="PASS", head_sha=head, by="tester")
    pending = [gate for gate in project.gates(task_id) if gate["status"] == "pending"]
    project.wf.decide_gate(
        pending[-1]["gate_id"], decision="approved", decided_by="human", expected_head_sha=head
    )
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "master.permission", "approve_and_merge", now=NOW)
        settings.set_setting(conn, "merge.check", "true", now=NOW)
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        '  echo "$@" | grep -q -- "--draft" || exit 1\n'
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        'for a in "$@"; do\n'
        '  if [ "$a" = "baseRefName" ] || [ "$a" = ".baseRefName" ]; then echo main; exit 0; fi\n'
        '  if [ "$a" = "headRefOid" ] || [ "$a" = ".headRefOid" ]; then\n'
        "    git ls-remote origin refs/pull/1/head | awk '{print $1}'\n"
        "    exit 0\n"
        "  fi\n"
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    assert MergeService(project.state).merge(task_id, "boss", folder=project.root) == "merged"
    finals = [gate for gate in project.gates(task_id) if gate["gate_type"] == "final_go_ahead"]
    gate_id = finals[-1]["gate_id"]
    with read_connection(project.state) as conn:
        did = master_gate.master_did(conn, [project.task(task_id)], now=project.wf._clock())
    merge = next(item for item in did if item["what"] == "merge")
    assert merge["can_send_back"] is True
    sent = master_gate.send_back(project.wf, gate_id, "undo")
    assert sent["revert"]["url"] == "https://example.test/pull/2"


def test_a_merge_the_human_ran_is_not_listed_under_master_did(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentplane.services.merge import MergeService

    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "merge.check", "true", now=NOW)
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do\n'
        '  if [ "$a" = "baseRefName" ] || [ "$a" = ".baseRefName" ]; then echo main; exit 0; fi\n'
        '  if [ "$a" = "headRefOid" ] || [ "$a" = ".headRefOid" ]; then\n'
        "    git ls-remote origin refs/pull/1/head | awk '{print $1}'\n"
        "    exit 0\n"
        "  fi\n"
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    assert (
        MergeService(project.state).merge(
            task_id, "human", folder=project.root, human_at_terminal=True
        )
        == "merged"
    )
    with read_connection(project.state) as conn:
        did = master_gate.master_did(conn, [project.task(task_id)], now=project.wf._clock())
    assert [item["what"] for item in did if item["what"] == "merge"] == []


def test_a_failed_revert_can_be_tried_again(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    _git(project.root, "push", "-q", "origin", f"{head}:main")
    _git(project.root, "fetch", "-q")
    project.pulls.mark_merged(task_id, 1, by="boss")
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    with pytest.raises(ValueError, match="Nothing was recorded"):
        master_gate.send_back(project.wf, gate_id, "late")
    assert not (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        '  echo "$@" | grep -q -- "--draft" || exit 1\n'
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    again = master_gate.send_back(project.wf, gate_id, "again")
    assert again["revert"]["url"] == "https://example.test/pull/2"
    assert not (project.gates(task_id)[-1]["payload"] or {}).get("revert_note")


def test_send_back_when_the_human_merged_by_hand(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    _git(project.root, "checkout", "-q", "main")
    _git(project.root, "merge", "-q", "--no-ff", "-m", "Merge pull request #1", "feat")
    _git(project.root, "push", "-q", "origin", "main")
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        '  echo "$@" | grep -q -- "--draft" || exit 1\n'
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    sent = master_gate.send_back(project.wf, gate_id, "not what I asked for")
    assert sent["revert"]["url"] == "https://example.test/pull/2"
    assert (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")
    assert head


def test_send_back_after_a_host_merge_the_board_was_not_told_about(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    other = tmp_path / "host"
    _git(tmp_path, "clone", "-q", str(project.remote), str(other))
    _git(other, "checkout", "-q", "main")
    _git(other, "fetch", "-q", "origin", f"{head}:feat")
    _git(other, "merge", "-q", "--no-ff", "-m", "Merge pull request #1", "feat")
    _git(other, "push", "-q", "origin", "main")
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        '  echo "$@" | grep -q -- "--draft" || exit 1\n'
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    sent = master_gate.send_back(project.wf, gate_id, "not what I asked for")
    assert sent["revert"]["url"] == "https://example.test/pull/2"
    assert project.task(task_id)["state"] == "done"
    assert (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")


def test_send_back_after_a_fetched_host_merge_the_board_was_not_told_about(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    other = tmp_path / "host"
    _git(tmp_path, "clone", "-q", str(project.remote), str(other))
    _git(other, "checkout", "-q", "main")
    _git(other, "fetch", "-q", "origin", f"{head}:feat")
    _git(other, "merge", "-q", "--ff-only", "feat")
    _git(other, "push", "-q", "origin", "main")
    _git(project.root, "fetch", "-q", "origin")
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        '  echo "$@" | grep -q -- "--draft" || exit 1\n'
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    sent = master_gate.send_back(project.wf, gate_id, "after fetch")
    assert sent["revert"]["url"] == "https://example.test/pull/2"
    assert project.task(task_id)["state"] == "done"


def test_send_back_after_a_host_squash_the_board_was_not_told_about(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    other = tmp_path / "host"
    _git(tmp_path, "clone", "-q", str(project.remote), str(other))
    _git(other, "checkout", "-q", "main")
    _git(other, "fetch", "-q", "origin", f"{head}:feat")
    _git(other, "merge", "-q", "--squash", "feat")
    _git(other, "-c", "user.name=t", "-c", "user.email=t@t.local", "commit", "-q", "-m", "squash")
    squash = _git(other, "rev-parse", "HEAD")
    _git(other, "push", "-q", "origin", "main")
    _git(project.root, "fetch", "-q", "origin")
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        '  echo "$@" | grep -q -- "--draft" || exit 1\n'
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        'for a in "$@"; do\n'
        '  if [ "$a" = "state" ] || [ "$a" = ".state" ]; then echo MERGED; exit 0; fi\n'
        '  if [ "$a" = "baseRefName" ] || [ "$a" = ".baseRefName" ]; then echo main; exit 0; fi\n'
        '  if [ "$a" = "headRefOid" ] || [ "$a" = ".headRefOid" ]; then\n'
        f"    echo {head}; exit 0\n"
        "  fi\n"
        '  if [ "$a" = "mergeCommit" ] || [ "$a" = ".mergeCommit.oid" ]; then\n'
        f"    echo {squash}; exit 0\n"
        "  fi\n"
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    sent = master_gate.send_back(project.wf, gate_id, "undo")
    assert sent["revert"]["url"] == "https://example.test/pull/2"
    assert project.task(task_id)["state"] == "done"
    _git(project.root, "fetch", "-q", "origin")
    _git(project.root, "checkout", "-q", "-B", "check-revert", "origin/revert-" + task_id + "-1")
    assert (project.root / "src/app/a.py").read_text(encoding="utf-8") == "one\n"


def test_send_back_after_a_host_rebase_the_board_was_not_told_about(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    other = tmp_path / "host"
    _git(tmp_path, "clone", "-q", str(project.remote), str(other))
    _git(other, "checkout", "-q", "main")
    _git(other, "fetch", "-q", "origin", f"{head}:feat")
    _git(other, "cherry-pick", head)
    landed = _git(other, "rev-parse", "HEAD")
    _git(other, "push", "-q", "origin", "main")
    _git(project.root, "fetch", "-q", "origin")
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        '  echo "$@" | grep -q -- "--draft" || exit 1\n'
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        'for a in "$@"; do\n'
        '  if [ "$a" = "state" ] || [ "$a" = ".state" ]; then echo MERGED; exit 0; fi\n'
        '  if [ "$a" = "baseRefName" ] || [ "$a" = ".baseRefName" ]; then echo main; exit 0; fi\n'
        '  if [ "$a" = "headRefOid" ] || [ "$a" = ".headRefOid" ]; then\n'
        f"    echo {head}; exit 0\n"
        "  fi\n"
        '  if [ "$a" = "mergeCommit" ] || [ "$a" = ".mergeCommit.oid" ]; then\n'
        f"    echo {landed}; exit 0\n"
        "  fi\n"
        '  if [ "$a" = "commits" ] || [ "$a" = ".commits[].oid" ]; then\n'
        f"    echo {head}; exit 0\n"
        "  fi\n"
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    sent = master_gate.send_back(project.wf, gate_id, "undo")
    assert sent["revert"]["url"] == "https://example.test/pull/2"
    assert project.task(task_id)["state"] == "done"


def test_send_back_says_when_it_cannot_tell_if_the_work_is_in_main(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    other = tmp_path / "host"
    _git(tmp_path, "clone", "-q", str(project.remote), str(other))
    _git(other, "checkout", "-q", "main")
    _git(other, "fetch", "-q", "origin", f"{head}:feat")
    _git(other, "merge", "-q", "--squash", "feat")
    _git(other, "-c", "user.name=t", "-c", "user.email=t@t.local", "commit", "-q", "-m", "squash")
    _git(other, "push", "-q", "origin", "main")
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    sent = master_gate.send_back(project.wf, gate_id, "undo")
    assert sent["revert_note"] == (
        "Main could not be checked: the remote or GitHub could not be read. "
        "If this work was merged, revert it by hand."
    )
    assert project.task(task_id)["state"] == "in_progress"
    assert (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")
    with read_connection(project.state) as conn:
        sent_events = [
            row
            for row in events.list_after_seq(conn, from_seq=0)
            if row["kind"] == "gate.changes_requested" and row["task_id"] == task_id
        ]
    assert sent_events
    assert (
        "Main could not be checked: the remote or GitHub could not be read."
        in sent_events[-1]["summary"]
    )


def _install_state_gh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    state: str | None,
    merge_commit: str = "",
) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    if state is None:
        body = "#!/bin/sh\nexit 1\n"
    else:
        merge_line = (
            '  if [ "$a" = "mergeCommit" ] || [ "$a" = ".mergeCommit.oid" ]; then\n'
            f"    echo {merge_commit}; exit 0\n"
            "  fi\n"
            if merge_commit
            else ""
        )
        body = (
            "#!/bin/sh\n"
            'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
            '  echo "$@" | grep -q -- "--draft" || exit 1\n'
            "  echo https://example.test/pull/2; exit 0\n"
            "fi\n"
            'for a in "$@"; do\n'
            '  if [ "$a" = "state" ] || [ "$a" = ".state" ]; then\n'
            f"    echo {state}; exit 0\n"
            "  fi\n"
            '  if [ "$a" = "baseRefName" ] || [ "$a" = ".baseRefName" ]; then\n'
            "    echo main; exit 0\n"
            "  fi\n"
            '  if [ "$a" = "headRefOid" ] || [ "$a" = ".headRefOid" ]; then\n'
            "    git ls-remote origin refs/pull/1/head | awk '{print $1}'\n"
            "    exit 0\n"
            "  fi\n"
            f"{merge_line}"
            "done\n"
            "exit 1\n"
        )
    gh.write_text(body, encoding="utf-8")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")


@pytest.mark.parametrize("host", ["OPEN", "MERGED", None])
@pytest.mark.parametrize("approved_on_main", [False, True])
@pytest.mark.parametrize("head_moved", [False, True])
def test_send_back_follows_approved_commit_or_host_merge(
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    host: str | None,
    approved_on_main: bool,
    head_moved: bool,
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    landed = ""
    if head_moved:
        _git(project.root, "checkout", "-q", "feat")
        project.write("src/app/a.py", "one\ntwo\nthree\n")
        moved = project.commit("moved")
        project.publish(moved)
    if approved_on_main:
        _git(project.root, "checkout", "-q", "main")
        _git(project.root, "merge", "-q", "--ff-only", head)
        _git(project.root, "push", "-q", "origin", "main")
        landed = head
    elif host == "MERGED":
        other = tmp_path / "host"
        _git(tmp_path, "clone", "-q", str(project.remote), str(other))
        _git(other, "checkout", "-q", "main")
        tip = moved if head_moved else head
        _git(other, "fetch", "-q", "origin", f"{tip}:feat")
        _git(other, "merge", "-q", "--squash", "feat")
        _git(
            other,
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t.local",
            "commit",
            "-q",
            "-m",
            "squash",
        )
        landed = _git(other, "rev-parse", "HEAD")
        _git(other, "push", "-q", "origin", "main")
    _install_state_gh(tmp_path, monkeypatch, state=host, merge_commit=landed)
    merged = approved_on_main or host == "MERGED"
    if merged and host is None:
        with pytest.raises(ValueError, match="Nothing was recorded"):
            master_gate.send_back(project.wf, gate_id, "undo")
        assert not (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")
        assert project.task(task_id)["state"] == "done"
        return
    sent = master_gate.send_back(project.wf, gate_id, "undo")
    if merged:
        assert sent["revert"]["url"] == "https://example.test/pull/2"
        assert project.task(task_id)["state"] == "done"
    elif host is None:
        assert "Main could not be checked" in sent["revert_note"]
        assert project.task(task_id)["state"] == "in_progress"
    else:
        assert sent.get("revert") is None
        assert project.task(task_id)["state"] == "in_progress"


def test_send_back_does_not_treat_an_open_pull_request_as_merged(project: Project) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    _git(project.root, "checkout", "-q", "main")
    project.write("src/app/a.py", "one\ntwo\n")
    project.commit("same change elsewhere")
    project.write("src/app/other.py", "later\n")
    project.commit("later")
    _git(project.root, "push", "-q", "origin", "main")
    sent = master_gate.send_back(project.wf, gate_id, "not merged")
    assert sent.get("revert") is None
    assert project.task(task_id)["state"] == "in_progress"
    _git(project.root, "fetch", "-q", "origin")
    assert "later" in _git(project.root, "show", "origin/main:src/app/other.py")


def test_send_back_after_a_recorded_merge_when_the_remote_is_unreachable(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentplane.services.merge import MergeService

    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "master.permission", "approve_and_merge", now=NOW)
        settings.set_setting(conn, "merge.check", "true", now=NOW)
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do\n'
        '  if [ "$a" = "baseRefName" ] || [ "$a" = ".baseRefName" ]; then echo main; exit 0; fi\n'
        '  if [ "$a" = "headRefOid" ] || [ "$a" = ".headRefOid" ]; then\n'
        "    git ls-remote origin refs/pull/1/head | awk '{print $1}'\n"
        "    exit 0\n"
        "  fi\n"
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    assert MergeService(project.state).merge(task_id, "boss", folder=project.root) == "merged"
    finals = [gate for gate in project.gates(task_id) if gate["gate_type"] == "final_go_ahead"]
    gate_id = finals[-1]["gate_id"]
    _git(project.root, "remote", "set-url", "origin", str(project.root / "missing.git"))
    with pytest.raises(ValueError, match="Nothing was recorded"):
        master_gate.send_back(project.wf, gate_id, "undo")
    assert not (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")
    assert head


def test_send_back_after_a_moved_head_was_squash_merged(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    _git(project.root, "checkout", "-q", "feat")
    project.write("src/app/a.py", "one\ntwo\nthree\n")
    moved = project.commit("moved")
    project.publish(moved)
    other = tmp_path / "host"
    _git(tmp_path, "clone", "-q", str(project.remote), str(other))
    _git(other, "checkout", "-q", "main")
    _git(other, "fetch", "-q", "origin", f"{moved}:feat")
    _git(other, "merge", "-q", "--squash", "feat")
    _git(other, "-c", "user.name=t", "-c", "user.email=t@t.local", "commit", "-q", "-m", "squash")
    squash = _git(other, "rev-parse", "HEAD")
    _git(other, "push", "-q", "origin", "main")
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        '  echo "$@" | grep -q -- "--draft" || exit 1\n'
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        'for a in "$@"; do\n'
        '  if [ "$a" = "state" ] || [ "$a" = ".state" ]; then echo MERGED; exit 0; fi\n'
        '  if [ "$a" = "baseRefName" ] || [ "$a" = ".baseRefName" ]; then echo main; exit 0; fi\n'
        '  if [ "$a" = "mergeCommit" ] || [ "$a" = ".mergeCommit.oid" ]; then\n'
        f"    echo {squash}; exit 0\n"
        "  fi\n"
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    sent = master_gate.send_back(project.wf, gate_id, "undo")
    assert sent["revert"]["url"] == "https://example.test/pull/2"
    assert project.task(task_id)["state"] == "done"
    assert head != moved


def test_send_back_of_a_plan_does_not_need_main(project: Project) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    _git(project.root, "remote", "remove", "origin")
    master_gate.send_back(project.wf, gate_id, "change it")
    assert project.task(task_id)["state"] == "planning"


def test_send_back_of_a_result_when_main_cannot_be_checked(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = (
        "Main could not be checked: the remote or GitHub could not be read. "
        "If this work was merged, revert it by hand."
    )

    def ready() -> tuple[str, str]:
        task_id = project.plan(["src/app/a.py"])
        master_gate.approve(project.wf, task_id, "boss")
        project.hand_in(task_id)
        master_gate.approve(project.wf, task_id, "boss")
        return task_id, project.gates(task_id)[-1]["gate_id"]

    task_id, gate_id = ready()
    _git(project.root, "remote", "remove", "origin")
    sent = master_gate.send_back(project.wf, gate_id, "change it")
    assert sent["revert_note"] == note
    assert project.task(task_id)["state"] == "in_progress"


def test_send_back_of_a_result_when_gh_cannot_answer(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    bad = tmp_path / "badbin"
    bad.mkdir()
    (bad / "gh").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (bad / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bad}{os.pathsep}{os.environ.get('PATH', '')}")
    sent = master_gate.send_back(project.wf, gate_id, "change it")
    assert sent["revert_note"] == (
        "Main could not be checked: the remote or GitHub could not be read. "
        "If this work was merged, revert it by hand."
    )
    assert project.task(task_id)["state"] == "in_progress"


def test_send_back_of_a_result_when_the_remote_is_offline(project: Project) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    _git(project.root, "remote", "set-url", "origin", str(project.root / "missing.git"))
    sent = master_gate.send_back(project.wf, gate_id, "change it")
    assert sent["revert_note"] == (
        "Main could not be checked: the remote or GitHub could not be read. "
        "If this work was merged, revert it by hand."
    )
    assert project.task(task_id)["state"] == "in_progress"


def test_send_back_of_a_result_when_the_folder_is_not_a_git_repository(
    project: Project,
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    git_dir = project.root / ".git"
    git_dir.rename(project.root / ".git-away")
    sent = master_gate.send_back(project.wf, gate_id, "change it")
    assert sent["revert_note"] == (
        "Main could not be checked: the remote or GitHub could not be read. "
        "If this work was merged, revert it by hand."
    )
    assert project.task(task_id)["state"] == "in_progress"


def test_send_back_records_when_no_revert_commit_is_sure(project: Project) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    project.pulls.mark_merged(task_id, 1, by="human")
    sent = master_gate.send_back(project.wf, gate_id, "undo")
    assert sent.get("revert") is None
    assert sent["revert_note"] == "No revert pull request was opened."
    assert (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")
    with read_connection(project.state) as conn:
        sent_events = [
            row
            for row in events.list_after_seq(conn, from_seq=0)
            if row["kind"] == "gate.changes_requested" and row["task_id"] == task_id
        ]
    assert sent_events
    assert "No revert pull request was opened." in sent_events[-1]["summary"]
    assert sent_events[-1]["payload"]["revert_note"] == "No revert pull request was opened."


def _merged_ready(project: Project) -> tuple[str, str, str]:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    _git(project.root, "push", "-q", "origin", f"{head}:main")
    _git(project.root, "fetch", "-q")
    project.pulls.mark_merged(task_id, 1, by="boss")
    return task_id, head, gate_id


def test_send_back_of_a_recorded_squash_with_the_remote_offline_refuses(
    project: Project,
) -> None:
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    _git(project.root, "checkout", "-q", "main")
    _git(project.root, "merge", "-q", "--squash", head)
    _git(project.root, "commit", "-q", "-m", "squash")
    _git(project.root, "push", "-q", "origin", "main")
    project.pulls.mark_merged(task_id, 1, by="boss")
    _git(project.root, "remote", "set-url", "origin", str(project.root / "missing.git"))

    with pytest.raises(ValueError, match="Nothing was recorded"):
        master_gate.send_back(project.wf, gate_id, "undo")

    assert not (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")
    assert project.task(task_id)["state"] == "done"


def test_send_back_keeps_a_commit_added_by_hand_to_the_revert_branch(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head, gate_id = _merged_ready(project)
    _install_state_gh(tmp_path, monkeypatch, state=None)
    branch = f"revert-{task_id}-1"
    with pytest.raises(ValueError, match=f"Pushed branch: {branch}"):
        master_gate.send_back(project.wf, gate_id, "undo")
    other = tmp_path / "by-hand"
    _git(tmp_path, "clone", "-q", "--branch", branch, str(project.remote), str(other))
    (other / "note.txt").write_text("added by hand\n", encoding="utf-8")
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", "by hand")
    _git(other, "push", "-q", "origin", branch)

    with pytest.raises(ValueError, match="was there already and was not changed"):
        master_gate.send_back(project.wf, gate_id, "again")

    kept = _git(project.remote, "rev-parse", f"refs/heads/{branch}")
    assert kept == _git(other, "rev-parse", "HEAD")
    assert not (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")


def test_send_back_names_a_revert_conflict(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head, gate_id = _merged_ready(project)
    _git(project.root, "checkout", "-q", "main")
    _git(project.root, "reset", "-q", "--hard", "origin/main")
    project.write("src/app/a.py", "one\nlater\n")
    project.commit("later edit")
    _git(project.root, "push", "-q", "origin", "main")
    _install_state_gh(tmp_path, monkeypatch, state="MERGED")
    with pytest.raises(ValueError, match="Nothing was recorded"):
        master_gate.send_back(project.wf, gate_id, "undo")
    assert not (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")
    with read_connection(project.state) as conn:
        did = master_gate.master_did(conn, [project.task(task_id)], now=project.wf._clock())
    merge = next(item for item in did if item["what"] == "merge")
    assert merge["can_send_back"] is True


def test_send_back_names_a_failed_gh_create_and_the_revert_branch(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head, gate_id = _merged_ready(project)
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        "  echo create failed >&2; exit 1\n"
        "fi\n"
        'for a in "$@"; do\n'
        '  if [ "$a" = "state" ] || [ "$a" = ".state" ]; then echo MERGED; exit 0; fi\n'
        '  if [ "$a" = "baseRefName" ] || [ "$a" = ".baseRefName" ]; then echo main; exit 0; fi\n'
        '  if [ "$a" = "headRefOid" ] || [ "$a" = ".headRefOid" ]; then\n'
        "    git ls-remote origin refs/pull/1/head | awk '{print $1}'\n"
        "    exit 0\n"
        "  fi\n"
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    with pytest.raises(ValueError, match="Nothing was recorded") as refused:
        master_gate.send_back(project.wf, gate_id, "undo")
    assert "create failed" in str(refused.value)
    assert f"Pushed branch: revert-{task_id}-1" in str(refused.value)
    assert not (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        '  echo "$@" | grep -q -- "--draft" || exit 1\n'
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        'for a in "$@"; do\n'
        '  if [ "$a" = "state" ] || [ "$a" = ".state" ]; then echo MERGED; exit 0; fi\n'
        '  if [ "$a" = "baseRefName" ] || [ "$a" = ".baseRefName" ]; then echo main; exit 0; fi\n'
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    again = master_gate.send_back(project.wf, gate_id, "again")
    assert again["revert"]["url"] == "https://example.test/pull/2"


def test_send_back_names_a_missing_git_user_name(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head, gate_id = _merged_ready(project)
    _install_state_gh(tmp_path, monkeypatch, state="MERGED")
    _git(project.root, "config", "user.name", "")
    with pytest.raises(ValueError, match="git user name"):
        master_gate.send_back(project.wf, gate_id, "undo")
    assert not (project.gates(task_id)[-1]["payload"] or {}).get("sent_back")


def test_a_gate_the_human_decided_cannot_be_sent_back(project: Project) -> None:
    task_id = project.plan(["src/app/a.py"])
    gate_id = project.gates(task_id)[0]["gate_id"]
    project.wf.decide_gate(gate_id, decision="approved")

    with pytest.raises(ValueError, match="only a master approval"):
        master_gate.send_back(project.wf, gate_id, "no")
