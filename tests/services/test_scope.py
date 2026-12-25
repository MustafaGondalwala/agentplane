"""``submit_work`` refuses changes outside the approved plan."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import roles, scope
from agentplane.services.pulls import PullService
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import workflow as workflow_repo
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

PLAN = ["src/a.py", "docs"]
REPORT = {"candidates": [], "none_reason": "Nothing new.", "used": []}


def _git(repo: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@t.local", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(repo), *identity, *args], check=True, capture_output=True)  # noqa: S603, S607


def _write(root: Path, name: str, text: str = "new\n") -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _project(tmp_path: Path, *, git: bool = True) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("src/a.py", "src/b.py", "docs/x.md"):
        _write(repo, name, f"{name}\n")
    _write(repo, ".gitignore", ".agentplane/\n.worktrees/\n*.log\n")
    if git:
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
    (repo / ".agentplane").mkdir()
    return repo


def _task(repo: Path, plan: list[str] = PLAN) -> tuple[WorkflowEngine, str]:
    flow = WorkflowEngine(repo / ".agentplane")
    tid = str(flow.create_task("Change a", "d", for_you=FOR_YOU)["task_id"])
    flow.assign_task(tid, "dev", assigned_by="human")
    gate = flow.submit_plan(
        tid,
        "dev",
        risks=plain_risks(),
        parts=plain_parts(),
        summary="Make the one change the task asks for",
        steps=["Edit src/a.py"],
        inputs=["src/a.py"],
        outputs=["src/a.py"],
        test_plan=["pytest"],
        files_to_touch=plan,
    )["gate"]["gate_id"]
    flow.decide_gate(gate, decision="approved", decided_by="human")
    return flow, tid


def _submit(flow: WorkflowEngine, tid: str, files: list[str]) -> dict[str, Any]:
    return flow.submit_work(
        tid,
        "dev",
        summary="done",
        changed_files=files,
        knowledge=REPORT,
        test_summary="pytest: passed",
    )


def _refused(flow: WorkflowEngine, tid: str, files: list[str]) -> str:
    with pytest.raises(ValueError, match="work refused") as caught:
        _submit(flow, tid, files)
    assert flow.get_task(tid)["state"] == "in_progress"
    return str(caught.value)


@pytest.mark.parametrize("stage", ["committed", "staged", "unstaged", "untracked"])
def test_a_change_outside_the_plan_is_refused(tmp_path: Path, stage: str) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _git(repo, "checkout", "-q", "-b", "work")
    name = "src/new.py" if stage == "untracked" else "src/b.py"
    _write(repo, name)
    if stage in ("staged", "committed"):
        _git(repo, "add", name)
    if stage == "committed":
        _git(repo, "commit", "-q", "-m", "extra")
    assert f"not in the approved plan: {name}" in _refused(flow, tid, [])


def test_planned_changes_and_ignored_files_pass(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/a.py")
    _write(repo, "docs/new.md")
    _write(repo, "debug.log")
    done = _submit(flow, tid, ["./src/a.py", str(repo / "docs" / "new.md")])
    assert done["task"]["state"] == "in_review"


def test_a_changed_file_left_out_of_files_is_refused(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/a.py")
    _write(repo, "docs/x.md")
    assert "missing from --files: docs/x.md" in _refused(flow, tid, ["src/a.py"])


def test_a_deleted_file_outside_the_plan_is_refused(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    (repo / "src" / "b.py").unlink()
    assert "not in the approved plan: src/b.py" in _refused(flow, tid, [])


def test_a_rename_needs_both_paths(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _git(repo, "mv", "src/a.py", "docs/a.py")
    assert "missing from --files: src/a.py" in _refused(flow, tid, ["docs/a.py"])
    assert _submit(flow, tid, ["src/a.py", "docs/a.py"])["task"]["state"] == "in_review"


def test_the_assignees_worktree_is_checked_not_the_main_checkout(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    tree = repo / ".worktrees" / "dev"
    _git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    _write(repo, "src/b.py")
    _write(tree, "src/a.py")
    _write(tree, "other.py")
    assert "not in the approved plan: other.py\n" in _refused(flow, tid, ["src/a.py"])
    (tree / "other.py").unlink()
    assert _submit(flow, tid, ["src/a.py"])["task"]["state"] == "in_review"


def test_commits_on_main_that_the_branch_has_are_not_the_workers(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/b.py")
    _git(repo, "commit", "-q", "-a", "-m", "someone else")
    _git(repo, "checkout", "-q", "-b", "work")
    assert _submit(flow, tid, [])["task"]["state"] == "in_review"


def test_the_refusal_never_prints_a_destructive_command(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/b.py")
    message = _refused(flow, tid, [])
    assert "Undo only changes you made yourself" in message
    assert "do not touch it" in message
    for command in ("git checkout", "git restore", "git reset", "git clean"):
        assert command not in message


@pytest.mark.parametrize("state", ["no git", "no git binary"])
def test_a_project_without_a_comparable_git_is_not_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    repo = _project(tmp_path, git=state == "no git binary")
    flow, tid = _task(repo)
    _write(repo, "src/b.py")
    if state == "no git binary":
        monkeypatch.setenv("PATH", "")
    assert _submit(flow, tid, [])["task"]["state"] == "in_review"


def test_a_broken_repository_refuses(tmp_path: Path) -> None:
    repo = _project(tmp_path, git=False)
    (repo / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
    flow, tid = _task(repo)
    with pytest.raises(ValueError, match="git failed"):
        _submit(flow, tid, [])


def test_a_git_timeout_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(*args: Any, **kwargs: Any) -> None:
        raise subprocess.TimeoutExpired("git", 30)

    repo = _project(tmp_path)
    monkeypatch.setattr(scope.subprocess, "run", slow)
    with pytest.raises(ValueError, match="timed out"):
        scope.changed_files(repo)


def _plan(flow: WorkflowEngine, tid: str, files: list[str], **over: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "summary": "Make the wider change the task turned out to need",
        "steps": ["Edit the files"],
        "inputs": ["src/a.py"],
        "outputs": ["src/a.py"],
        "test_plan": ["pytest"],
        "files_to_touch": files,
        "risks": plain_risks(),
    }
    return flow.submit_plan(tid, "dev", parts=plain_parts(), **{**fields, **over})


def test_an_approved_wider_plan_is_the_one_checked(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/b.py")
    assert f"submit-plan --id {tid}" in _refused(flow, tid, [])
    wider = _plan(flow, tid, [*PLAN, "src/b.py"])
    assert wider["task"]["state"] == "plan_review"
    flow.decide_gate(wider["gate"]["gate_id"], decision="approved")
    assert _submit(flow, tid, ["src/b.py"])["task"]["state"] == "in_review"


@pytest.mark.parametrize("decision", ["rejected", "changes_requested"])
def test_a_refused_wider_plan_keeps_the_earlier_one(tmp_path: Path, decision: str) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    wider = _plan(flow, tid, [*PLAN, "src/b.py"])
    done = flow.decide_gate(wider["gate"]["gate_id"], decision=decision)["task"]
    assert (done["state"], done["owned_paths"]) == ("in_progress", PLAN)
    _write(repo, "src/b.py")
    assert "not in the approved plan: src/b.py" in _refused(flow, tid, [])


def test_an_invalid_wider_plan_leaves_the_task_in_progress(tmp_path: Path) -> None:
    flow, tid = _task(_project(tmp_path))
    result = _plan(flow, tid, PLAN, summary="")
    assert result["gate"] is None
    assert result["task"]["state"] == "in_progress"


@pytest.mark.parametrize(
    "entry",
    [
        "src/a.py src/b.py docs/new.md",
        "src/new.py src/other.py",
        "new.py, other.py",
        "src/new.py,src/other.py",
        "src/newdir tests/newdir",
        "docs/x.md docs",
    ],
)
def test_a_plan_with_several_paths_in_one_entry_is_refused(tmp_path: Path, entry: str) -> None:
    flow, tid = _task(_project(tmp_path))
    result = _plan(flow, tid, [entry])
    assert result["gate"] is None
    assert result["task"]["state"] == "in_progress"
    assert "several paths in one" in result["validation"]["errors"][0]


@pytest.mark.parametrize(
    "entry", ["docs/my notes.md", "docs/new notes v2.md", "docs/to do.md", "docs/a, b.md"]
)
def test_a_name_with_spaces_is_kept(tmp_path: Path, entry: str) -> None:
    repo = _project(tmp_path)
    _write(repo, "docs/my notes.md")
    flow, tid = _task(repo)
    assert _plan(flow, tid, [*PLAN, entry])["gate"] is not None


def test_only_the_assignee_widens_a_plan(tmp_path: Path) -> None:
    flow, tid = _task(_project(tmp_path))
    with pytest.raises(ValueError, match="cannot submit plan"):
        flow.submit_plan(
            tid,
            "other",
            risks=plain_risks(),
            parts=plain_parts(),
            summary="Make the wider change the task turned out to need",
            steps=["Edit"],
            inputs=["a"],
            outputs=["a"],
            test_plan=["pytest"],
            files_to_touch=["src/b.py"],
        )


def test_files_already_changed_at_approval_are_not_counted(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    _write(repo, "src/b.py", "the human is editing\n")
    _write(repo, "notes.txt")
    (repo / "docs" / "x.md").unlink()
    (repo / "link").symlink_to("src/a.py")
    flow, tid = _task(repo, ["src/a.py"])
    # A wider approval must not record the worker's own change as an old one.
    _write(repo, "mine.py")
    wider = _plan(flow, tid, ["src/a.py", "src/c.py"])
    flow.decide_gate(wider["gate"]["gate_id"], decision="approved")
    assert "not in the approved plan: mine.py\n" in _refused(flow, tid, [])
    (repo / "mine.py").unlink()
    _write(repo, "src/b.py", "the worker edited it too\n")
    assert "not in the approved plan: src/b.py\n" in _refused(flow, tid, [])
    _write(repo, "src/b.py", "the human is editing\n")
    assert _submit(flow, tid, [])["task"]["state"] == "in_review"


def _finish(flow: WorkflowEngine, tid: str, files: list[str]) -> None:
    _submit(flow, tid, files)
    for kind in ("code_review", "qa_test"):
        flow.submit_review(tid, "human", kind=kind, verdict="pass", summary="ok")


def test_an_old_task_waiting_at_gate_2_does_not_excuse(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, old = _task(repo, ["src"])
    _finish(flow, old, [])
    assert flow.get_task(old)["state"] == "final_gate"
    _, tid = _task(repo, ["src/a.py"])
    _write(repo, "src/b.py")
    assert "not in the approved plan: src/b.py" in _refused(flow, tid, [])


def test_a_task_that_finished_during_this_one_excuses(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo, ["src/a.py"])
    _, other = _task(repo, ["src/b.py"])
    _write(repo, "src/b.py")
    _finish(flow, other, ["src/b.py"])
    gate = flow.pending_gates(gate_type="final_go_ahead")[0]["gate_id"]
    flow.decide_gate(gate, decision="approved")
    assert flow.get_task(other)["state"] == "done"
    assert _submit(flow, tid, [])["task"]["state"] == "in_review"


@pytest.mark.parametrize(("end", "excuses"), [("block", True), ("cancel", False)])
def test_a_blocked_task_excuses_and_a_cancelled_one_never(
    tmp_path: Path, end: str, excuses: bool
) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo, ["src/a.py"])
    _, other = _task(repo, ["src/b.py"])
    _write(repo, "src/b.py")
    if end == "block":
        flow.block_task(other, "stop", actor="human")
    else:
        flow.cancel_task(other, "stop")
    if excuses:
        assert _submit(flow, tid, [])["task"]["state"] == "in_review"
    else:
        assert "not in the approved plan: src/b.py" in _refused(flow, tid, [])


def test_the_baseline_is_not_returned_to_agents(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    _write(repo, "notes.txt")
    flow, tid = _task(repo)
    seen = [flow.get_task(tid), flow.board_snapshot(), flow.sync_agent("dev")]
    assert "notes.txt" not in str(seen)
    assert "'baseline'" not in str(seen)
    with read_connection(repo / ".agentplane") as conn:
        checkout = workflow_repo.first_approval(conn, tid)[1]["checkouts"][str(repo)]
        assert "notes.txt" in checkout["files"]


def test_a_commit_made_directly_on_main_after_approval_is_counted(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/b.py")
    _git(repo, "commit", "-q", "-a", "-m", "straight to main")
    assert "not in the approved plan: src/b.py" in _refused(flow, tid, [])


@pytest.mark.parametrize("worktree", [False, True], ids=["folder", "worktree"])
def test_a_project_in_a_subfolder_of_a_repository_is_checked(
    tmp_path: Path, worktree: bool
) -> None:
    mono = tmp_path / "mono"
    mono.mkdir()
    _write(mono, "app/src/a.py")
    _write(mono, "other/x.py")
    _git(mono, "init", "-q", "-b", "main")
    _git(mono, "add", "-A")
    _git(mono, "commit", "-q", "-m", "base")
    repo = mono / "app"
    (repo / ".agentplane").mkdir()
    _write(repo, ".agentplane/state.txt")
    flow, tid = _task(repo, ["src/a.py"])
    work = repo
    if worktree:
        tree = repo / ".worktrees" / "dev"
        _git(mono, "worktree", "add", "-q", "-b", "work", str(tree))
        work = tree / "app"
    _write(work, "src/a.py", "changed\n")
    _write(work, "src/extra.py")
    assert "not in the approved plan: src/extra.py\n" in _refused(flow, tid, ["src/a.py"])
    (work / "src" / "extra.py").unlink()
    assert _submit(flow, tid, ["src/a.py"])["task"]["state"] == "in_review"


@pytest.mark.parametrize("folder", ["empty", "own repository", "registered", "below a worktree"])
def test_a_folder_the_agent_made_or_named_does_not_replace_the_repository(
    tmp_path: Path, folder: str
) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/b.py")
    decoy = tmp_path / "decoy" if folder == "registered" else repo / ".worktrees" / "dev"
    if folder == "below a worktree":
        _git(repo, "worktree", "add", "-q", "-b", "w", str(tmp_path / "tree"))
        decoy = tmp_path / "tree" / "src"
    decoy.mkdir(parents=True, exist_ok=True)
    if folder == "own repository":
        _git(decoy, "init", "-q")
    if folder in ("registered", "below a worktree"):
        with write_connection(repo / ".agentplane") as conn:
            roles.register_agent(
                conn,
                agent_id="dev",
                role="coding",
                tier=None,
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={"worktree": str(decoy)},
                human_via=None,
                now="2026-12-13T00:00:00+00:00",
            )
    assert "not in the approved plan: src/b.py" in _refused(flow, tid, [])


def test_a_main_branch_with_another_name_does_not_pass_silently(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    _git(repo, "branch", "-m", "main", "trunk")
    flow, tid = _task(repo)
    _git(repo, "checkout", "-q", "-b", "work")
    _write(repo, "src/b.py")
    _git(repo, "commit", "-q", "-a", "-m", "extra")
    assert "not in the approved plan: src/b.py" in _refused(flow, tid, [])
    _git(repo, "checkout", "-q", "--orphan", "unrelated")
    _git(repo, "commit", "-q", "-m", "no shared history")
    done = _submit(flow, tid, [])
    assert done["task"]["state"] == "in_review"
    assert "commits were not checked" in done["warnings"][0]


def test_a_plan_entry_may_end_in_two_stars(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo, ["src/**"])
    _write(repo, "src/b.py")
    assert _submit(flow, tid, ["src/b.py"])["task"]["state"] == "in_review"


def test_a_registered_worktree_of_the_repository_is_checked(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    tree = tmp_path / "elsewhere"
    _git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    with write_connection(repo / ".agentplane") as conn:
        roles.register_agent(
            conn,
            agent_id="dev",
            role="coding",
            tier=None,
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={"worktree": str(tree)},
            human_via=None,
            now="2026-12-13T00:00:00+00:00",
        )
    flow, tid = _task(repo)
    _write(tree, "src/b.py")
    assert "not in the approved plan: src/b.py" in _refused(flow, tid, [])


@pytest.mark.parametrize("listed", [["src/a.py"], []], ids=["planned", "not listed"])
def test_work_done_in_the_repository_beside_an_unused_worktree_is_checked(
    tmp_path: Path, listed: list[str]
) -> None:
    repo = _project(tmp_path)
    _git(repo, "worktree", "add", "-q", "-b", "work", str(repo / ".worktrees" / "dev"))
    _write(repo, "notes.txt")
    flow, tid = _task(repo)
    _write(repo, "src/a.py")
    _write(repo, "src/b.py")
    message = _refused(flow, tid, listed)
    assert "not in the approved plan: src/b.py\n" in message
    (repo / "src" / "b.py").unlink()
    _git(repo, "checkout", "-q", "src/b.py")
    assert _submit(flow, tid, ["src/a.py"])["task"]["state"] == "in_review"


def test_the_uncommitted_files_of_init_do_not_stop_a_task(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    for name in (".claude/settings.json", ".mcp.json", "AGENTS.md"):
        _write(repo, name)
    flow, tid = _task(repo)
    _write(repo, "src/a.py")
    _write(repo, ".claude/settings.local.json")
    assert _submit(flow, tid, ["src/a.py"])["task"]["state"] == "in_review"


def test_another_agent_is_not_shown_the_file_list(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/b.py")
    with pytest.raises(PermissionError) as caught:
        flow.submit_work(
            tid, "other", summary="done", knowledge=REPORT, test_summary="pytest: passed"
        )
    assert "src/b.py" not in str(caught.value)


def test_the_knowledge_log_the_plane_writes_never_counts(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    log = ".agentplane/knowledge/candidates.jsonl"
    _write(repo, log, "{}\n")
    _git(repo, "add", "-f", log)
    _git(repo, "commit", "-q", "-m", "track the log")
    flow, first = _task(repo)
    _, second = _task(repo)
    _submit(flow, first, [])
    _write(repo, log, "{}\n{}\n")
    flow.submit_review(first, "human", kind="code_review", verdict="fail", summary="again")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "sent back, nothing to change")
    assert _submit(flow, first, [])["task"]["state"] == "in_review"
    assert _submit(flow, second, [])["task"]["state"] == "in_review"
    _write(repo, ".agentplane/modules.toml")
    _git(repo, "add", "-f", ".agentplane/modules.toml")
    assert scope.changed_files(repo) == ({".agentplane/modules.toml"}, True)


@pytest.mark.parametrize(
    "name",
    [
        "__pycache__/a.cpython-311.pyc",
        "src/.pytest_cache/v/x",
        "node_modules/pkg/index.js",
        "pkg.egg-info/PKG-INFO",
        ".DS_Store",
        "docs/.coverage",
        "src/a.pyc",
    ],
)
def test_untracked_generated_files_do_not_count(tmp_path: Path, name: str) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _write(repo, name)
    assert _submit(flow, tid, [])["task"]["state"] == "in_review"


def test_a_tracked_file_in_a_generated_folder_counts(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    _write(repo, "build/script.py")
    _git(repo, "add", "-f", "build/script.py")
    _git(repo, "commit", "-q", "-m", "tracked build script")
    flow, tid = _task(repo)
    _write(repo, "build/script.py", "changed\n")
    assert "not in the approved plan: build/script.py" in _refused(flow, tid, [])


@pytest.mark.parametrize("change", ["new", "edit", "delete", "after first commit"])
def test_a_repository_without_a_commit_is_checked(tmp_path: Path, change: str) -> None:
    repo = _project(tmp_path, git=False)
    _git(repo, "init", "-q", "-b", "main")
    flow, tid = _task(repo)
    _write(repo, "src/a.py", "planned\n")
    name = "src/new.py" if change == "new" else "src/b.py"
    if change == "delete":
        (repo / name).unlink()
    else:
        _write(repo, name, "changed\n")
    if change == "after first commit":
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "first")
    _write(repo, "__pycache__/a.pyc")
    assert f"not in the approved plan: {name}\n" in _refused(flow, tid, ["src/a.py"])


def test_without_a_commit_and_without_a_record_the_result_warns(tmp_path: Path) -> None:
    repo = _project(tmp_path, git=False)
    flow, tid = _task(repo)  # approved before there was a repository
    _git(repo, "init", "-q", "-b", "main")
    assert "nothing was checked" in _submit(flow, tid, [])["warnings"][0]


def _from(flow: WorkflowEngine, tid: str, folder: Path, files: list[str]) -> dict[str, Any]:
    return flow.submit_work(
        tid,
        "dev",
        summary="done",
        changed_files=files,
        knowledge=REPORT,
        folder=folder,
        test_summary="pytest: passed",
    )


def test_the_worktree_it_is_run_in_is_checked_when_it_holds_the_work(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    stale = repo / ".worktrees" / "dev"
    _git(repo, "worktree", "add", "-q", "-b", "old", str(stale))
    _write(stale, "src/b.py")
    _git(stale, "commit", "-q", "-a", "-m", "another task")
    flow, tid = _task(repo)
    tree = repo / ".worktrees" / "dev-second"
    _git(repo, "worktree", "add", "-q", "-b", "second", str(tree))
    _write(tree, "src/a.py")

    done = _from(flow, tid, tree / "src", ["src/a.py"])

    assert done["task"]["state"] == "in_review"
    assert done["event"]["payload"]["branch"] == "second"


@pytest.mark.parametrize("where", ["clean worktree", "other repository", "no folder"])
def test_standing_in_another_folder_avoids_nothing(tmp_path: Path, where: str) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    tree = repo / ".worktrees" / "dev"
    _git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    _write(tree, "src/a.py")
    _write(tree, "src/b.py")
    other = tmp_path / "elsewhere"
    if where == "clean worktree":
        _git(repo, "worktree", "add", "-q", "-b", "clean", str(other))
    elif where == "other repository":
        other.mkdir()
        _git(other, "init", "-q", "-b", "main")
        _write(other, "src/a.py")

    with pytest.raises(ValueError, match=r"not in the approved plan: src/b\.py") as caught:
        _from(flow, tid, other, ["src/a.py"])

    message = str(caught.value)
    assert f"Checked: {tree.resolve()} (work)" in message.replace(str(tree), str(tree.resolve()))
    assert "run submit-work inside it" in message


@pytest.mark.parametrize("extra_has_planned_work", [True, False])
def test_work_in_a_second_worktree_does_not_hide_the_agents_own(
    tmp_path: Path, extra_has_planned_work: bool
) -> None:
    repo = _project(tmp_path)
    own = repo / ".worktrees" / "dev"
    _git(repo, "worktree", "add", "-q", "-b", "work", str(own))
    flow, tid = _task(repo)
    if extra_has_planned_work:
        _write(own, "src/a.py")
    _write(own, "src/b.py")
    second = repo / ".worktrees" / "dev-second"
    _git(repo, "worktree", "add", "-q", "-b", "second", str(second))
    _write(second, "src/a.py")

    with pytest.raises(ValueError, match=r"not in the approved plan: src/b\.py") as caught:
        _from(flow, tid, second, ["src/a.py"])

    assert "(work)" in str(caught.value)


@pytest.mark.parametrize("pruned", [False, True])
def test_an_agents_folder_git_cannot_read_is_refused_not_skipped(
    tmp_path: Path, pruned: bool
) -> None:
    repo = _project(tmp_path)
    own = repo / ".worktrees" / "dev"
    _git(repo, "worktree", "add", "-q", "-b", "work", str(own))
    flow, tid = _task(repo)
    _write(own, "src/a.py")
    _write(own, "src/b.py")
    (own / ".git").unlink()
    if pruned:
        _git(repo, "worktree", "prune")
    second = repo / ".worktrees" / "dev-second"
    _git(repo, "worktree", "add", "-q", "-b", "second", str(second))
    _write(second, "src/a.py")

    with pytest.raises(ValueError, match=r"has no \.git file"):
        _from(flow, tid, second, ["src/a.py"])


def _clone(tmp_path: Path, bare: Path) -> Path:
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(bare), str(other)], check=True, capture_output=True)  # noqa: S603, S607
    return other


def _with_origin(tmp_path: Path) -> tuple[Path, Path]:
    """A project with an origin, and someone else's clone of it."""
    repo = _project(tmp_path)
    bare = tmp_path / "origin.git"
    _git(repo, "clone", "-q", "--bare", ".", str(bare))
    _git(repo, "remote", "add", "origin", str(bare))
    _git(repo, "fetch", "-q", "origin")
    _git(repo, "config", "user.email", "t@t.local")
    return repo, _clone(tmp_path, bare)


def _their_push(other: Path, *names: str, email: str = "them@t.local") -> None:
    _git(other, "pull", "-q", "--ff-only")
    for name in names:
        _write(other, name, "theirs\n")
    _git(other, "add", "-A")
    _git(other, "-c", f"user.email={email}", "commit", "-q", "-m", "theirs")
    _git(other, "push", "-q")


def _commit_all(repo: Path, message: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


@pytest.mark.parametrize("how", ["pull", "pull --rebase", "merge"])
def test_commits_pulled_into_the_main_checkout_do_not_count(tmp_path: Path, how: str) -> None:
    repo, other = _with_origin(tmp_path)
    flow, tid = _task(repo)
    tree = repo / ".worktrees" / "dev"
    _git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    _write(tree, "src/a.py")
    _commit_all(tree, "mine")
    _their_push(other, "src/b.py", "docs/x.md")
    if how == "merge":
        _git(repo, "fetch", "-q", "origin")
        _git(repo, "merge", "-q", "--ff-only", "origin/main")
    else:
        _git(repo, *how.split(), "-q", "origin", "main")
    # Run from the main checkout, where the pulled commits are.
    assert _from(flow, tid, repo, ["src/a.py"])["task"]["state"] == "in_review"


def test_work_in_the_main_checkout_is_counted_without_what_was_pulled(tmp_path: Path) -> None:
    repo, other = _with_origin(tmp_path)
    flow, tid = _task(repo)
    _their_push(other, "src/b.py")
    _git(repo, "pull", "-q", "--ff-only", "origin", "main")
    _write(repo, "src/a.py")
    assert _submit(flow, tid, ["src/a.py"])["task"]["state"] == "in_review"


@pytest.mark.parametrize("pushed", [False, True], ids=["local", "pushed"])
def test_a_commit_made_on_main_still_counts_after_a_pull(tmp_path: Path, pushed: bool) -> None:
    repo, other = _with_origin(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/mine.py")
    _commit_all(repo, "straight to main")
    if pushed:
        _git(repo, "push", "-q", "origin", "main")
    _their_push(other, "src/b.py")
    _git(repo, "pull", "-q", "--no-rebase", "--no-edit", "origin", "main")
    message = _refused(flow, tid, [])
    assert "not in the approved plan: src/mine.py\n" in message
    assert "src/b.py" not in message


def test_a_commit_pushed_from_main_counts_without_any_pull(tmp_path: Path) -> None:
    repo, _ = _with_origin(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/b.py")
    _commit_all(repo, "straight to main")
    _git(repo, "push", "-q", "origin", "main")
    assert "not in the approved plan: src/b.py" in _refused(flow, tid, [])


def test_without_a_reflog_pulled_commits_still_count(tmp_path: Path) -> None:
    repo, other = _with_origin(tmp_path)
    _git(repo, "config", "core.logAllRefUpdates", "false")
    shutil.rmtree(repo / ".git" / "logs")
    flow, tid = _task(repo)
    _their_push(other, "src/b.py")
    _git(repo, "pull", "-q", "--ff-only", "origin", "main")
    assert "not in the approved plan: src/b.py" in _refused(flow, tid, [])


def test_an_own_commit_pushed_from_another_clone_counts_after_a_pull(tmp_path: Path) -> None:
    repo, other = _with_origin(tmp_path)
    flow, tid = _task(repo)
    _their_push(other, "src/evil.py", email="T@t.local")
    _git(repo, "pull", "-q", "--ff-only", "origin", "main")
    _write(repo, "src/a.py")
    message = _refused(flow, tid, ["src/a.py"])
    assert "not in the approved plan: src/evil.py\n" in message


def test_a_merged_branch_does_not_count_whoever_committed_it(tmp_path: Path) -> None:
    repo, other = _with_origin(tmp_path)
    flow, tid = _task(repo)
    _git(other, "checkout", "-q", "-b", "feature")
    _write(other, "src/b.py")
    _commit_all(other, "another task")
    _git(other, "checkout", "-q", "main")
    _git(other, "merge", "-q", "--no-ff", "--no-edit", "feature")
    _git(other, "push", "-q")
    _git(repo, "pull", "-q", "--ff-only", "origin", "main")
    assert _submit(flow, tid, [])["task"]["state"] == "in_review"


def _merged_work(tmp_path: Path, *names: str, how: str = "merge") -> tuple[Any, ...]:
    """A branch with ``names`` changed, merged into origin beside someone else's commit."""
    repo, other = _with_origin(tmp_path)
    flow, tid = _task(repo)
    tree = repo / ".worktrees" / "dev"
    _git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    for name in names:
        _write(tree, name, "mine\n")
    _commit_all(tree, "mine")
    head = scope.head_of(tree)[1]
    assert head
    _git(tree, "push", "-q", "origin", "work")
    _their_push(other, "src/b.py")
    _git(other, "fetch", "-q")
    if how == "merge":
        _git(other, "merge", "-q", "--no-ff", "--no-edit", "origin/work")
    elif how == "squash":
        _git(other, "merge", "-q", "--squash", "origin/work")
        _git(other, "commit", "-q", "-m", "squashed")
    else:
        _git(other, "reset", "-q", "--hard", "origin/work")
        _git(other, "push", "-q", "--force")
    if how != "fast-forward":
        _git(other, "push", "-q")
    _git(repo, "pull", "-q", "--ff-only", "origin", "main")
    return repo, flow, tid, head


def _link(repo: Path, tid: str, head: str, state: str = "merged") -> None:
    PullService(repo / ".agentplane").link(tid, 7, by="dev", head_sha=head, state=state)


@pytest.mark.parametrize("how", ["merge", "squash", "fast-forward"])
def test_merged_work_is_handed_in_by_the_files_of_its_pull_request(
    tmp_path: Path, how: str
) -> None:
    repo, flow, tid, head = _merged_work(tmp_path, "src/a.py", how=how)
    _link(repo, tid, head)
    done = _submit(flow, tid, ["src/a.py"])
    assert done["task"]["state"] == "in_review"
    assert "warnings" not in done


@pytest.mark.parametrize("how", ["merge", "squash", "fast-forward"])
def test_a_merged_file_outside_the_plan_is_refused(tmp_path: Path, how: str) -> None:
    repo, flow, tid, head = _merged_work(tmp_path, "src/a.py", "src/extra.py", how=how)
    _link(repo, tid, head)
    message = _refused(flow, tid, ["src/a.py"])
    assert "not in the approved plan: src/extra.py\n" in message
    assert "src/b.py" not in message
    assert "merged PR #7" in message


def test_a_merged_file_left_out_of_files_is_refused(tmp_path: Path) -> None:
    repo, flow, tid, head = _merged_work(tmp_path, "src/a.py", "docs/x.md")
    _link(repo, tid, head[:12])
    assert "missing from --files: docs/x.md" in _refused(flow, tid, ["src/a.py"])


def test_a_head_on_main_counts_as_merged_before_the_link_says_so(tmp_path: Path) -> None:
    repo, flow, tid, head = _merged_work(tmp_path, "src/extra.py")
    _link(repo, tid, head, state="ready")
    assert "not in the approved plan: src/extra.py" in _refused(flow, tid, [])


def test_an_open_pull_request_changes_nothing(tmp_path: Path) -> None:
    repo, _ = _with_origin(tmp_path)
    flow, tid = _task(repo)
    _link(repo, tid, "0" * 40, state="ready")
    _write(repo, "src/a.py")
    assert _submit(flow, tid, ["src/a.py"])["task"]["state"] == "in_review"


def test_a_closed_pull_request_is_not_checked(tmp_path: Path) -> None:
    repo, flow, tid, head = _merged_work(tmp_path, "src/extra.py")
    _link(repo, tid, head, state="closed")
    assert _submit(flow, tid, [])["task"]["state"] == "in_review"


def test_a_merged_head_that_was_not_fetched_is_refused(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _link(repo, tid, "0" * 40)
    with pytest.raises(ValueError, match=r"git fetch origin pull/7/head"):
        _submit(flow, tid, ["src/a.py"])
    assert flow.get_task(tid)["state"] == "in_progress"


def test_merged_work_without_a_linked_pull_request_is_refused(tmp_path: Path) -> None:
    _, flow, tid, _ = _merged_work(tmp_path, "src/a.py")
    assert "link-pr --id" in _refused(flow, tid, ["src/a.py"])


@pytest.mark.parametrize("place", ["repo/.worktrees/elsewhere", "sibling"])
def test_work_in_a_worktree_that_is_not_checked_is_refused(tmp_path: Path, place: str) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    tree = tmp_path / place
    _git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    _write(tree, "src/a.py")
    _write(tree, "src/unplanned.py")
    for listed in (["src/a.py"], [str(tree / "src" / "a.py")]):
        with pytest.raises(ValueError, match="none of the listed files shows as changed"):
            _from(flow, tid, repo, listed)
    with pytest.raises(ValueError, match=r"not in the approved plan: src/unplanned\.py"):
        _from(flow, tid, tree, ["src/a.py"])
    (tree / "src" / "unplanned.py").unlink()
    assert _from(flow, tid, tree, ["src/a.py"])["task"]["state"] == "in_review"


@pytest.mark.parametrize("listed", [["debug.log"], []], ids=["ignored", "none"])
def test_a_hand_in_with_nothing_git_would_show_passes(tmp_path: Path, listed: list[str]) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "debug.log")
    assert _submit(flow, tid, listed)["task"]["state"] == "in_review"


def test_one_listed_file_without_a_change_only_warns(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/a.py")
    done = _submit(flow, tid, ["src/a.py", "docs/x.md"])
    assert "were not checked: docs/x.md" in done["warnings"][0]


def _on_develop(tmp_path: Path) -> Path:
    """A project that works on develop, far ahead of main."""
    repo = _project(tmp_path)
    _git(repo, "checkout", "-q", "-b", "develop")
    for number in range(5):
        _write(repo, f"lib/{number}.py")
    _commit_all(repo, "long history")
    return repo


def test_a_worktree_cut_from_develop_is_compared_with_develop(tmp_path: Path) -> None:
    repo = _on_develop(tmp_path)
    flow, tid = _task(repo)
    tree = repo / ".worktrees" / "dev"
    _git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    _write(tree, "src/a.py")
    _write(tree, "src/b.py")
    _commit_all(tree, "mine")
    message = _refused(flow, tid, ["src/a.py"])
    assert "not in the approved plan: src/b.py\n" in message
    assert "lib/" not in message
    _git(tree, "checkout", "-q", "develop", "--", "src/b.py")
    assert _submit(flow, tid, ["src/a.py"])["task"]["state"] == "in_review"


def test_work_committed_on_develop_in_the_repository_is_counted(tmp_path: Path) -> None:
    repo = _on_develop(tmp_path)
    flow, tid = _task(repo)
    _write(repo, "src/b.py")
    _commit_all(repo, "straight to develop")
    assert "src/b.py" in _refused(flow, tid, [])


def test_a_narrower_fix_plan_keeps_the_earlier_files(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    flow, tid = _task(repo)
    fix = _plan(flow, tid, ["src/b.py"])
    done = flow.decide_gate(fix["gate"]["gate_id"], decision="approved")["task"]
    assert done["owned_paths"] == [*PLAN, "src/b.py"]
    _write(repo, "src/a.py")
    _write(repo, "src/b.py")
    assert _submit(flow, tid, ["src/a.py", "src/b.py"])["task"]["state"] == "in_review"
