"""``task show`` sizes the plan; a hand-in sizes the real change."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import master_gate, work_size
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import settings
from tests.plan_parts import plain_parts, plain_risks
from tests.services.test_master_gate import Project
from tests.services.test_workflow_service import (
    Clock,
    RecordingKnowledge,
    _none_knowledge,
    _setup,
)
from tests.task_text import FOR_YOU


def _git(root: Path, *args: str) -> None:
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *identity, *args],  # noqa: S607
        check=True,
        capture_output=True,
    )


@pytest.fixture
def project(tmp_path: Path) -> tuple[Path, WorkflowEngine]:
    """A git repository with one commit on main, and its plane in ``.agentplane``."""
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".gitignore").write_text(".agentplane/\n")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("one\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "start")
    state = tmp_path / ".agentplane"
    state.mkdir()
    _setup(state)
    return tmp_path, WorkflowEngine(state, clock=Clock(), knowledge=RecordingKnowledge())


def _git_head(project: Project) -> str:
    done = subprocess.run(  # noqa: S603
        ["git", "-C", str(project.root), "rev-parse", "HEAD"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _approved(wf: WorkflowEngine, files: list[str]) -> str:
    task_id = str(wf.create_task("Change a", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(
        task_id, "ap-core", reviewer="ap-architect", qa_agent="ap-qa", assigned_by="human"
    )
    plan: dict[str, Any] = {
        "summary": "Change the first source file",
        "steps": ["Step 1"],
        "inputs": ["src/a.py"],
        "outputs": ["src/a.py"],
        "test_plan": ["uv run pytest"],
        "files_to_touch": files,
        "risks": plain_risks(),
        "parts": plain_parts(),
    }
    sent = wf.submit_plan(task_id, "ap-core", **plan)
    assert sent["validation"]["valid"], sent["validation"]["errors"]
    gate = sent["gate"]
    wf.decide_gate(gate["gate_id"], decision="approved", decided_by="human")
    return task_id


def _hand_in(wf: WorkflowEngine, task_id: str, files: list[str]) -> dict[str, Any]:
    return wf.submit_work(
        task_id,
        "ap-core",
        summary="done",
        changed_files=files,
        test_summary="1 passed",
        knowledge=_none_knowledge(),
    )


def test_task_show_gives_the_size_of_the_plan(project: tuple[Path, WorkflowEngine]) -> None:
    root, wf = project
    bare = str(wf.create_task("No plan", "Desc", for_you=FOR_YOU)["task_id"])
    assert wf.get_task(bare)["size"] is None

    task_id = _approved(wf, ["src/a.py"])
    assert wf.get_task(task_id)["size"]["size"] == "small"

    with write_connection(root / ".agentplane") as conn:
        settings.set_setting(conn, "protected.paths", "src/a.py", now="t")
    assert wf.get_task(task_id)["size"]["size"] == "big"


@pytest.mark.parametrize(("added", "size"), [(10, "small"), (400, "big")])
def test_a_hand_in_gives_the_size_of_the_real_change(
    project: tuple[Path, WorkflowEngine], added: int, size: str
) -> None:
    root, wf = project
    task_id = _approved(wf, ["src/a.py", "src/new.py"])
    _git(root, "switch", "-qc", "work")
    (root / "src" / "a.py").write_text("one\n" + "x\n" * added)
    _git(root, "commit", "-qam", "change")
    (root / "src" / "new.py").write_text("untracked\n")

    result = _hand_in(wf, task_id, ["src/a.py", "src/new.py"])

    assert result["size"]["size"] == size, result["size"]
    assert result["event"]["payload"]["size"] == result["size"]
    assert f"{added + 1} changed lines" in result["size"]["reason"]


def test_a_change_that_cannot_be_measured_is_big_and_is_still_handed_in(
    tmp_path: Path,
) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock(), knowledge=RecordingKnowledge())
    task_id = _approved(wf, ["src/a.py"])

    result = _hand_in(wf, task_id, ["src/a.py"])

    assert result["size"]["size"] == "big"
    assert result["task"]["state"] == "in_review"


def test_a_refused_second_plan_does_not_set_the_size(
    project: tuple[Path, WorkflowEngine],
) -> None:
    _root, wf = project
    task_id = str(wf.create_task("Change a", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(
        task_id, "ap-core", reviewer="ap-architect", qa_agent="ap-qa", assigned_by="human"
    )
    refused = wf.submit_plan(
        task_id,
        "ap-core",
        summary="",
        steps=[],
        inputs=[],
        outputs=[],
        test_plan=[],
        files_to_touch=["src/a.py"],
    )
    assert refused["validation"]["valid"] is False
    assert wf.get_task(task_id)["size"] is None


@pytest.mark.parametrize("entry", ["src/**", "./src", "src/", "src\\pkg"])
def test_a_whole_folder_in_a_plan_is_big(project: tuple[Path, WorkflowEngine], entry: str) -> None:
    root, _wf = project
    (root / "src" / "pkg").mkdir()
    state = root / ".agentplane"
    plan = {"status": "pending_approval", "files_to_touch": [entry]}
    with read_connection(state) as conn:
        answer = work_size.of_plan(state, conn, [plan])
    assert answer is not None
    assert answer["size"] == "big"


def test_the_size_is_that_of_the_approved_plans_not_of_a_later_one(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, _wf = project
    state = root / ".agentplane"
    approved = {"status": "approved", "files_to_touch": ["src/a.py"]}
    waiting = {"status": "pending_approval", "files_to_touch": ["uv.lock"]}
    refused = {"status": "validation_failed", "files_to_touch": ["uv.lock"]}
    with read_connection(state) as conn:
        kept = work_size.of_plan(state, conn, [approved, waiting, refused])
        both = work_size.of_plan(
            state, conn, [approved, {"status": "approved", "files_to_touch": ["uv.lock"]}]
        )
        alone = work_size.of_plan(state, conn, [waiting])
    assert kept is not None
    assert kept["size"] == "small"
    assert both is not None
    assert both["size"] == "big"
    assert alone is not None
    assert alone["reason"].endswith("This is the plan waiting for approval.")


def test_task_show_keeps_the_size_of_the_change_after_a_hand_in(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, wf = project
    task_id = _approved(wf, ["src/a.py"])
    _git(root, "switch", "-qc", "work")
    (root / "src" / "a.py").write_text("one\n" + "x\n" * 400)
    _git(root, "commit", "-qam", "change")

    result = _hand_in(wf, task_id, ["src/a.py"])

    assert result["size"]["size"] == "big"
    assert wf.get_task(task_id)["size"] == result["size"]


def test_work_committed_before_gate_one_is_measured_without_a_file_list(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, wf = project
    _git(root, "switch", "-qc", "work")
    (root / "src" / "a.py").write_text("one\n" + "x\n" * 400)
    _git(root, "commit", "-qam", "change")
    task_id = _approved(wf, ["src/a.py"])

    result = _hand_in(wf, task_id, [])

    assert result["size"]["size"] == "big", result["size"]
    assert "400 changed lines" in result["size"]["reason"]
    assert wf.get_task(task_id)["size"] == result["size"]


def test_a_wider_plan_after_a_send_back_is_not_hidden_by_the_old_small_change(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, wf = project
    task_id = _approved(wf, ["src/a.py"])
    _git(root, "switch", "-qc", "work")
    (root / "src" / "a.py").write_text("two\n")
    _git(root, "commit", "-qam", "change")
    handed_in = _hand_in(wf, task_id, ["src/a.py"])["size"]
    wf.submit_review(task_id, "ap-qa", kind="qa_test", verdict="fail", summary="wrong")
    assert wf.get_task(task_id)["size"] == handed_in

    plan: dict[str, Any] = {
        "summary": "Change the CI file too",
        "steps": ["Step 1"],
        "inputs": ["src/a.py"],
        "outputs": ["src/a.py"],
        "test_plan": ["uv run pytest"],
        "files_to_touch": ["src/a.py", ".github/workflows/ci.yml"],
        "risks": plain_risks(),
        "parts": plain_parts(),
    }
    gate = wf.submit_plan(task_id, "ap-core", **plan)["gate"]
    wf.decide_gate(gate["gate_id"], decision="approved", decided_by="human")

    assert wf.get_task(task_id)["size"]["size"] == "big"


def _building(project: Project) -> str:
    """A task with an approved plan and a branch to work on."""
    task_id = project.plan(["src/app/a.py"])
    gate_id = project.gates(task_id)[0]["gate_id"]
    project.wf.decide_gate(gate_id, decision="approved", decided_by="human")
    _git(project.root, "switch", "-qc", "feat")
    return task_id


def _submit(project: Project, task_id: str) -> dict[str, Any]:
    return project.wf.submit_work(
        task_id,
        "worker",
        summary="done",
        changed_files=["src/app/a.py"],
        test_summary="1 passed",
        knowledge=_none_knowledge(),
    )


def _handed_in(project: Project) -> str:
    """A small result: handed in and linked as pull request 1, not yet reviewed."""
    task_id = _building(project)
    head = _commit_lines(project, 1)
    _submit(project, task_id)
    project.pulls.link(task_id, 1, by="worker", head_sha=head, state="ready")
    return task_id


def _commit_lines(project: Project, added: int) -> str:
    """Commit ``added`` lines on top of the start and push them as the head of the PR."""
    project.write("src/app/a.py", "one\n" + "x\n" * added)
    head = project.commit(f"{added} lines")
    project.publish(head)
    return head


def _pass(project: Project, task_id: str, who: str, kind: str, head: str | None) -> None:
    project.wf.submit_review(
        task_id, who, kind=kind, verdict="pass", summary="ran it", head_sha=head
    )


def _shown(project: Project, task_id: str) -> dict[str, str]:
    return dict(project.wf.get_task(task_id)["size"])


@pytest.mark.parametrize(("added", "size"), [(2, "small"), (500, "big")])
def test_the_result_shows_the_size_of_the_commit_the_tester_passed(
    tmp_path: Path, added: int, size: str
) -> None:
    project = Project(tmp_path)
    task_id = _handed_in(project)
    later = _commit_lines(project, added)
    project.pulls.link(task_id, 1, by="worker", head_sha=later)
    assert "1 changed line " in _shown(project, task_id)["reason"], "nothing is tested yet"

    _pass(project, task_id, "critic", "code_review", later)
    _pass(project, task_id, "tester", "qa_test", later)
    project.pulls.link(task_id, 1, by="tester", ci="pass")

    shown = _shown(project, task_id)
    assert shown["size"] == size, shown
    assert f"{added} changed lines" in shown["reason"]


def test_a_later_verdict_on_the_pull_request_moves_the_size(tmp_path: Path) -> None:
    project = Project(tmp_path)
    task_id = _handed_in(project)
    _pass(project, task_id, "tester", "qa_test", _git_head(project))
    later = _commit_lines(project, 500)
    project.pulls.link(task_id, 1, by="worker", head_sha=later)
    assert _shown(project, task_id)["size"] == "small", "the new head is not tested"

    project.pulls.verdict(task_id, 1, by="tester", verdict="PASS", head_sha=later)

    assert _shown(project, task_id)["size"] == "big"


def test_two_tested_pull_requests_are_not_small(tmp_path: Path) -> None:
    project = Project(tmp_path)
    task_id = _handed_in(project)
    first = _git_head(project)
    second = _commit_lines(project, 2)
    project.pulls.link(task_id, 2, by="worker", head_sha=second, state="ready")

    project.pulls.verdict(task_id, 1, by="tester", verdict="PASS", head_sha=first)
    one = _shown(project, task_id)["size"]
    project.pulls.verdict(task_id, 2, by="tester", verdict="PASS", head_sha=second)

    assert one == "small"
    assert _shown(project, task_id) == {
        "size": "big",
        "reason": "Big: more than one commit was tested, so the whole is not measured.",
    }


def test_after_the_result_is_decided_the_size_of_the_hand_in_is_shown(tmp_path: Path) -> None:
    project = Project(tmp_path)
    task_id = _handed_in(project)
    later = _commit_lines(project, 500)
    project.pulls.link(task_id, 1, by="worker", head_sha=later)
    _pass(project, task_id, "critic", "code_review", later)
    _pass(project, task_id, "tester", "qa_test", later)
    project.pulls.link(task_id, 1, by="tester", ci="pass")
    project.wf.decide_gate(project.gates(task_id)[-1]["gate_id"], decision="approved")

    assert project.task(task_id)["state"] == "done"
    assert "1 changed line " in _shown(project, task_id)["reason"]


def test_a_test_pass_of_an_earlier_hand_in_does_not_set_the_size(tmp_path: Path) -> None:
    project = Project(tmp_path)
    task_id = _handed_in(project)
    _pass(project, task_id, "tester", "qa_test", _git_head(project))
    project.wf.submit_review(task_id, "critic", kind="code_review", verdict="fail", summary="wrong")
    _commit_lines(project, 500)
    project.wf.submit_work(
        task_id,
        "worker",
        summary="done again",
        changed_files=["src/app/a.py"],
        test_summary="1 passed",
        knowledge=_none_knowledge(),
    )

    shown = _shown(project, task_id)

    assert shown["size"] == "big", shown
    assert "500 changed lines" in shown["reason"]


def test_a_tested_commit_already_on_main_is_not_small(tmp_path: Path) -> None:
    project = Project(tmp_path)
    task_id = _handed_in(project)
    head = _git_head(project)
    _pass(project, task_id, "tester", "qa_test", head)
    _git(project.root, "push", "-q", "origin", f"{head}:main")
    _git(project.root, "fetch", "-q")

    assert _shown(project, task_id) == {
        "size": "big",
        "reason": "Big: no changed files were found to measure.",
    }


@pytest.mark.parametrize("head", ["HEAD", "feat", "1234567890abcdef"])
def test_a_tested_head_that_is_no_known_commit_is_big(
    project: tuple[Path, WorkflowEngine], head: str
) -> None:
    root, wf = project
    task_id = _approved(wf, ["src/a.py"])
    _git(root, "switch", "-qc", "feat")
    (root / "src" / "a.py").write_text("two\n")
    _git(root, "commit", "-qam", "change")
    _git(root, "update-ref", "refs/remotes/origin/main", "main")
    _hand_in(wf, task_id, ["src/a.py"])

    wf.submit_review(
        task_id, "ap-qa", kind="qa_test", verdict="pass", summary="ran it", head_sha=head
    )

    assert wf.get_task(task_id)["size"] == {
        "size": "big",
        "reason": "Big: the tested commit could not be measured.",
    }


def test_without_an_origin_a_tested_commit_cannot_be_measured(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, wf = project
    task_id = _approved(wf, ["src/a.py"])
    _git(root, "switch", "-qc", "feat")
    (root / "src" / "a.py").write_text("two\n")
    _git(root, "commit", "-qam", "change")
    assert _hand_in(wf, task_id, ["src/a.py"])["size"]["size"] == "small"

    command = ["git", "-C", str(root), "rev-parse", "HEAD"]
    done = subprocess.run(command, check=True, capture_output=True, text=True)  # noqa: S603
    head = done.stdout.strip()
    wf.submit_review(
        task_id, "ap-qa", kind="qa_test", verdict="pass", summary="ran it", head_sha=head
    )

    assert wf.get_task(task_id)["size"]["reason"] == (
        "Big: the tested commit could not be measured."
    )


def test_a_waiting_plan_names_its_own_size_beside_the_approved_one(
    project: tuple[Path, WorkflowEngine],
) -> None:
    _root, wf = project
    task_id = _approved(wf, ["src/a.py"])
    before = wf.get_task(task_id)["size"]
    wf.submit_plan(
        task_id,
        "ap-core",
        summary="Change the lock file too",
        steps=["Step 1"],
        inputs=["src/a.py"],
        outputs=["src/a.py"],
        test_plan=["uv run pytest"],
        files_to_touch=["src/a.py", "uv.lock"],
        risks=plain_risks(),
        parts=plain_parts(),
    )

    shown = wf.get_task(task_id)["size"]

    assert shown["size"] == "small", "the approved work is still small"
    assert shown["reason"].startswith(before["reason"])
    assert "If the waiting plan is approved, the work is Big: uv.lock is " in shown["reason"]


def test_the_master_check_measures_the_head_of_the_pull_request(tmp_path: Path) -> None:
    project = Project(tmp_path)
    task_id = _handed_in(project)
    head = _git_head(project)
    _pass(project, task_id, "critic", "code_review", head)
    _pass(project, task_id, "tester", "qa_test", head)
    project.pulls.link(task_id, 1, by="tester", ci="pass")
    gate = project.gates(task_id)[-1]
    assert master_gate.refusals_for(project.state, gate, "boss", ask_remote=True) == []

    later = _commit_lines(project, 500)
    project.pulls.link(task_id, 1, by="tester", head_sha=later, ci="pass")
    untested = master_gate.refusals_for(project.state, gate, "boss", ask_remote=True)
    project.pulls.verdict(task_id, 1, by="tester", verdict="PASS", head_sha=later)
    tested = master_gate.refusals_for(project.state, gate, "boss", ask_remote=True)

    assert any("no test pass on its current head" in line for line in untested), untested
    assert any("500 changed lines" in line for line in tested), tested


def test_two_plans_each_small_say_big_together(project: tuple[Path, WorkflowEngine]) -> None:
    _root, wf = project
    task_id = _approved(wf, [f"src/a{n}.py" for n in range(4)])
    wf.submit_plan(
        task_id,
        "ap-core",
        summary="Change four more files",
        steps=["Step 1"],
        inputs=["src/a.py"],
        outputs=["src/a.py"],
        test_plan=["uv run pytest"],
        files_to_touch=[f"src/b{n}.py" for n in range(4)],
        risks=plain_risks(),
        parts=plain_parts(),
    )

    shown = wf.get_task(task_id)["size"]

    assert shown["size"] == "small", "the approved work is still small"
    assert shown["reason"].endswith(
        "If the waiting plan is approved, the work is Big: 8 files outside tests and docs, over 5."
    )


_OLDER = {"size": "big", "reason": "Big: the tested version is older than the work handed in."}


@pytest.mark.parametrize("added", [2, 500])
def test_a_pass_on_a_commit_older_than_the_hand_in_is_big(tmp_path: Path, added: int) -> None:
    project = Project(tmp_path)
    task_id = _building(project)
    older = _commit_lines(project, 1)
    _commit_lines(project, added)
    _submit(project, task_id)

    _pass(project, task_id, "tester", "qa_test", older)

    assert _shown(project, task_id) == _OLDER


def test_a_pull_request_linked_at_an_older_commit_is_big(tmp_path: Path) -> None:
    project = Project(tmp_path)
    task_id = _building(project)
    older = _commit_lines(project, 1)
    project.pulls.link(task_id, 1, by="worker", head_sha=older, state="ready")
    _commit_lines(project, 500)
    _submit(project, task_id)
    _pass(project, task_id, "critic", "code_review", older)
    _pass(project, task_id, "tester", "qa_test", older)
    project.pulls.link(task_id, 1, by="tester", ci="pass")

    assert _shown(project, task_id) == _OLDER
    gate = project.gates(task_id)[-1]
    found = master_gate.refusals_for(project.state, gate, "boss", ask_remote=False)
    assert any("older than the work handed in" in line for line in found), found


def test_a_pass_on_a_commit_of_another_branch_is_big(tmp_path: Path) -> None:
    project = Project(tmp_path)
    task_id = _building(project)
    _commit_lines(project, 500)
    _submit(project, task_id)
    _git(project.root, "switch", "-qc", "other", "main")
    project.write("src/app/a.py", "one\ntwo\n")
    elsewhere = project.commit("elsewhere")

    _pass(project, task_id, "tester", "qa_test", elsewhere)

    assert _shown(project, task_id)["reason"] == (
        "Big: the tested version does not contain the work handed in."
    )


@pytest.mark.parametrize("committed", [0, 1])
def test_work_handed_in_uncommitted_stays_big(tmp_path: Path, committed: int) -> None:
    project = Project(tmp_path)
    task_id = _building(project)
    if committed:
        _commit_lines(project, committed)
    project.write("src/app/a.py", "one\n" + "y\n" * 500)
    assert _submit(project, task_id)["size"]["size"] == "big"
    project.write("src/app/a.py", "one\nx\n" if committed else "one\n")
    tested = _commit_lines(project, 2)

    _pass(project, task_id, "tester", "qa_test", tested)

    assert _shown(project, task_id) == {
        "size": "big",
        "reason": "Big: the hand-in measured more than its commit holds.",
    }


def test_work_made_smaller_after_the_hand_in_is_measured_as_tested(tmp_path: Path) -> None:
    project = Project(tmp_path)
    task_id = _building(project)
    _commit_lines(project, 500)
    _submit(project, task_id)
    smaller = _commit_lines(project, 2)

    _pass(project, task_id, "tester", "qa_test", smaller)

    assert _shown(project, task_id)["size"] == "small"


def test_an_unknown_handed_in_commit_cannot_be_compared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project(tmp_path)
    task_id = _building(project)
    head = _commit_lines(project, 1)
    for name in ("head_of", "submitted_head"):
        monkeypatch.setattr(f"agentplane.services.workflow.{name}", lambda *_: (None, None))
    _submit(project, task_id)

    _pass(project, task_id, "tester", "qa_test", head)

    assert _shown(project, task_id)["reason"] == (
        "Big: the tested version cannot be compared with the work handed in."
    )


def _set_limit(root: Path, key: str, value: str) -> None:
    with write_connection(root / ".agentplane") as conn:
        settings.set_setting(conn, key, value, now="t")


def test_a_plan_within_the_set_file_limit_is_small_and_one_above_is_big(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, wf = project
    _set_limit(root, "master.small_max_files", "6")
    six = _approved(wf, [f"src/a{n}.py" for n in range(6)])
    assert wf.get_task(six)["size"]["size"] == "small"
    seven = _approved(wf, [f"src/b{n}.py" for n in range(7)])
    shown = wf.get_task(seven)["size"]
    assert shown == {"size": "big", "reason": "Big: 7 files outside tests and docs, over 6."}


@pytest.mark.parametrize("value", ["0", "-1", "many", "5.5"])
def test_a_bad_file_limit_keeps_five_files(
    project: tuple[Path, WorkflowEngine], value: str
) -> None:
    root, wf = project
    _set_limit(root, "master.small_max_files", value)
    task_id = _approved(wf, [f"src/a{n}.py" for n in range(6)])
    shown = wf.get_task(task_id)["size"]
    assert shown == {"size": "big", "reason": "Big: 6 files outside tests and docs, over 5."}


def test_a_change_within_the_set_line_limit_is_small_and_one_above_is_big(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, wf = project
    _set_limit(root, "master.small_max_lines", "20")
    small_id = _approved(wf, ["src/a.py"])
    _git(root, "switch", "-qc", "work")
    (root / "src" / "a.py").write_text("one\n" + "x\n" * 19)
    _git(root, "commit", "-qam", "change")
    assert _hand_in(wf, small_id, ["src/a.py"])["size"]["size"] == "small"

    _git(root, "switch", "-q", "main")
    big_id = _approved(wf, ["src/a.py"])
    _git(root, "switch", "-qc", "more")
    (root / "src" / "a.py").write_text("one\n" + "x\n" * 21)
    _git(root, "commit", "-qam", "more")
    shown = _hand_in(wf, big_id, ["src/a.py"])["size"]
    assert shown == {
        "size": "big",
        "reason": "Big: 21 changed lines outside tests and docs, over 20.",
        "max_files": "5",
        "max_lines": "20",
    }


@pytest.mark.parametrize("value", ["0", "-3", "lots"])
def test_a_bad_line_limit_keeps_three_hundred_lines(
    project: tuple[Path, WorkflowEngine], value: str
) -> None:
    root, wf = project
    _set_limit(root, "master.small_max_lines", value)
    task_id = _approved(wf, ["src/a.py"])
    _git(root, "switch", "-qc", "work")
    (root / "src" / "a.py").write_text("one\n" + "x\n" * 400)
    _git(root, "commit", "-qam", "change")
    shown = _hand_in(wf, task_id, ["src/a.py"])["size"]
    assert shown["size"] == "big"
    assert shown["reason"].endswith("over 300.")


def test_a_wide_limit_does_not_make_a_protected_file_small(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, wf = project
    _set_limit(root, "master.small_max_files", "20")
    task_id = _approved(wf, ["uv.lock"])
    assert wf.get_task(task_id)["size"]["size"] == "big"


@pytest.mark.parametrize(("before", "added"), [(None, 301), ("10", 20)])
def test_a_line_limit_raised_after_the_hand_in_counts_for_the_tested_commit(
    tmp_path: Path, before: str | None, added: int
) -> None:
    project = Project(tmp_path)
    if before:
        _set_limit(project.root, "master.small_max_lines", before)
    task_id = _building(project)
    head = _commit_lines(project, added)
    assert _submit(project, task_id)["size"]["size"] == "big"
    _set_limit(project.root, "master.small_max_lines", "1000")

    _pass(project, task_id, "tester", "qa_test", head)

    assert _shown(project, task_id) == {
        "size": "small",
        "reason": f"Small: {added} changed lines outside tests and docs, none protected.",
    }


def test_a_file_limit_raised_after_the_hand_in_counts_for_the_tested_commit(
    tmp_path: Path,
) -> None:
    project = Project(tmp_path)
    files = [f"src/app/m{n}.py" for n in range(6)]
    task_id = project.plan(files)
    project.wf.decide_gate(project.gates(task_id)[0]["gate_id"], decision="approved")
    _git(project.root, "switch", "-qc", "feat")
    for name in files:
        project.write(name, "x\n")
    head = project.commit("six files")
    project.publish(head)
    handed = project.wf.submit_work(
        task_id,
        "worker",
        summary="done",
        changed_files=files,
        test_summary="1 passed",
        knowledge=_none_knowledge(),
    )
    assert handed["size"]["reason"] == "Big: 6 files outside tests and docs, over 5."
    _set_limit(project.root, "master.small_max_files", "6")

    _pass(project, task_id, "tester", "qa_test", head)

    assert _shown(project, task_id)["size"] == "small"


@pytest.mark.parametrize("measured", [True, False])
def test_a_raised_limit_does_not_hide_what_the_commit_does_not_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, measured: bool
) -> None:
    project = Project(tmp_path)
    task_id = _building(project)
    head = _commit_lines(project, 400)
    if measured:
        project.write("src/app/a.py", "one\n" + "y\n" * 500)
    else:
        monkeypatch.setattr("agentplane.services.work_size.line_changes", lambda *_: None)
    assert _submit(project, task_id)["size"]["size"] == "big"
    project.write("src/app/a.py", "one\n" + "x\n" * 400)
    _set_limit(project.root, "master.small_max_lines", "1000")

    _pass(project, task_id, "tester", "qa_test", head)

    assert _shown(project, task_id) == {
        "size": "big",
        "reason": "Big: the hand-in measured more than its commit holds.",
    }
