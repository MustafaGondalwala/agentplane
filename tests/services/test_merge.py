"""Merge run against a scratch repository and a bare remote, never this project."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import master_gate
from agentplane.services import merge as merge_mod
from agentplane.services.merge import MergeService
from agentplane.services.pulls import PullService
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents, settings
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import talk as talk_repo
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
    """A scratch repository with origin, one finished task and a passing check."""

    def __init__(self, base: Path) -> None:
        self.base = base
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
            settings.set_setting(conn, "master.permission", "approve_and_merge", now=NOW)
            settings.set_setting(conn, "merge.check", "true", now=NOW)
        self.wf = WorkflowEngine(self.state)
        self.pulls = PullService(self.state)
        self.merge = MergeService(self.state)

    @staticmethod
    def _agent(conn: Any, name: str, tier: str) -> None:
        agents.upsert_agent(
            conn,
            agent_id=name,
            role="coding",
            tier=tier,
            parent_agent=None,
            runtime="cli",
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
        _git(self.root, "push", "-q", "-f", "origin", f"{head}:refs/pull/1/head")
        _git(self.root, "push", "-q", "-f", "origin", f"{head}:refs/heads/feat")

    def finish(
        self, *, state: str = "ready", texts: tuple[str, ...] = ("one\ntwo\n",)
    ) -> tuple[str, str]:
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
            files_to_touch=["src/app/a.py"],
            risks=plain_risks(),
            parts=plain_parts(),
        )
        assert planned["gate"] is not None, planned["validation"]
        gate1 = planned["gate"]["gate_id"]
        self.wf.decide_gate(gate1, decision="approved", decided_by="human")
        _git(self.root, "checkout", "-q", "-b", "feat")
        for text in texts:
            self.write("src/app/a.py", text)
            _git(self.root, "add", "-A")
            _git(self.root, "commit", "-q", "--allow-empty", "-m", "change")
        head = _git(self.root, "rev-parse", "HEAD")
        self.publish(head)
        self.wf.submit_work(
            task_id,
            "worker",
            summary="done",
            changed_files=["src/app/a.py"],
            test_summary="pytest: 1 passed",
            knowledge={"candidates": [], "none_reason": "Nothing new.", "used": []},
        )
        self.pulls.link(task_id, 1, by="worker", title="Change a", head_sha=head, state=state)
        for who, kind in (("critic", "code_review"), ("tester", "qa_test")):
            self.wf.submit_review(
                task_id, who, kind=kind, verdict="pass", summary="ran it", head_sha=head
            )
        self.pulls.link(task_id, 1, by="tester", ci="pass")
        self.pulls.verdict(task_id, 1, verdict="PASS", head_sha=head, by="tester")
        pending = [g for g in self.gates(task_id) if g["status"] == "pending"]
        self.wf.decide_gate(
            pending[-1]["gate_id"],
            decision="approved",
            decided_by="human",
            expected_head_sha=head,
        )
        _git(self.root, "checkout", "-q", "main")
        return task_id, head

    def gates(self, task_id: str) -> list[dict[str, Any]]:
        with read_connection(self.state) as conn:
            return repo.gates_for_task(conn, task_id)

    def task(self, task_id: str) -> dict[str, Any]:
        with read_connection(self.state) as conn:
            found = repo.get_task(conn, task_id)
        assert found is not None
        return found

    def pull(self, task_id: str) -> dict[str, Any]:
        with read_connection(self.state) as conn:
            row = pulls_repo.get_pull(conn, task_id, 1)
        assert row is not None
        return row


def install_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
        "    git ls-remote origin refs/heads/feat | awk '{print $1}'\n"
        "    exit 0\n"
        "  fi\n"
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    install_gh(tmp_path, monkeypatch)
    return Project(tmp_path)


def test_all_checks_pass_and_the_scratch_repository_merges(project: Project) -> None:
    task_id, head = project.finish()
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    assert project.pull(task_id)["state"] == "merged"
    _git(project.root, "fetch", "-q", "origin")
    assert _git(project.root, "merge-base", "--is-ancestor", head, "origin/main") == ""
    assert project.task(task_id)["state"] == "done"


def test_a_moved_head_reopens_the_task_and_orders_the_worker(project: Project) -> None:
    task_id, _head = project.finish()
    project.write("src/app/a.py", "one\ntwo\nthree\n")
    moved = project.commit("moved")
    project.publish(moved)
    with pytest.raises(ValueError, match="moved"):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert project.task(task_id)["state"] == "in_progress"
    assert project.pull(task_id)["state"] == "ready"
    assert _ordered(project, task_id, "worker")


def test_a_draft_is_refused(project: Project) -> None:
    task_id, head = project.finish()
    project.pulls.link(task_id, 1, by="worker", head_sha=head, state="draft")
    with pytest.raises(ValueError, match="draft"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_a_trial_merge_conflict_reopens_the_task_and_orders_the_worker(project: Project) -> None:
    task_id, _head = project.finish()
    project.write("src/app/a.py", "conflict\n")
    project.commit("main moved first")
    _git(project.root, "push", "-q", "origin", "main")
    with pytest.raises(ValueError, match="conflicted"):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert project.task(task_id)["state"] == "in_progress"
    assert _ordered(project, task_id, "worker")


def test_a_failing_combined_check_is_refused(project: Project) -> None:
    task_id, _head = project.finish()
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "merge.check", "false", now=NOW)
    with pytest.raises(ValueError, match="combined check"):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert project.pull(task_id)["state"] == "ready"


def test_a_named_task_that_is_not_done_is_refused(project: Project) -> None:
    task_id, head = project.finish()
    other = project.wf.create_task("Other", "d", for_you=FOR_YOU, created_by="boss")
    other_id = str(other["task_id"])
    project.pulls.link(other_id, 1, by="worker", title="Change a", head_sha=head, state="ready")
    with pytest.raises(ValueError, match="not done"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_a_second_merge_is_refused_while_the_lock_is_held(project: Project) -> None:
    task_id, _head = project.finish()
    holder = subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-c",
            "import fcntl,sys,time; p=sys.argv[1]; f=open(p,'a+'); "
            "fcntl.flock(f.fileno(), fcntl.LOCK_EX); time.sleep(30)",
            str(project.state / "merge.lock"),
        ]
    )
    try:
        for _ in range(50):
            if (project.state / "merge.lock").exists():
                try:
                    project.merge.merge(task_id, "boss", folder=project.root)
                except ValueError as err:
                    if "Another merge" in str(err):
                        break
            time.sleep(0.05)
        else:
            raise AssertionError("the held lock was not refused")
        holder.kill()
        holder.wait(timeout=5)
        assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait(timeout=5)


def test_no_git_or_no_pull_request_leaves_the_merge_with_the_human(
    project: Project, tmp_path: Path
) -> None:
    task_id, _head = project.finish()
    empty = tmp_path / "noglit"
    empty.mkdir()
    with pytest.raises(ValueError, match="no git"):
        project.merge.merge(task_id, "boss", folder=empty)
    bare = project.wf.create_task("No pull", "d", for_you=FOR_YOU, created_by="boss")
    with pytest.raises(ValueError, match="no pull request"):
        project.merge.merge(str(bare["task_id"]), "boss", folder=project.root)


def test_permission_and_caller_refusals(project: Project) -> None:
    task_id, _head = project.finish()
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "master.permission", "approve", now=NOW)
    with pytest.raises(ValueError, match="approve and merge"):
        project.merge.merge(task_id, "boss", folder=project.root)
    with pytest.raises(ValueError, match="only the human or the master"):
        project.merge.merge(task_id, "worker", folder=project.root)


def test_main_moved_during_the_check_is_refused(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head = project.finish()

    def move_main(trial: Path, command: str) -> None:
        other = project.base / "other"
        _git(project.base, "clone", "-q", str(project.remote), str(other))
        (other / "extra.txt").write_text("x\n", encoding="utf-8")
        _git(other, "add", "-A")
        _git(other, "commit", "-q", "-m", "main moved")
        _git(other, "push", "-q", "origin", "main")

    monkeypatch.setattr(merge_mod, "_run_check", move_main)
    with pytest.raises(ValueError, match="Main moved"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_a_protected_main_names_the_host_merge(project: Project) -> None:
    task_id, head = project.finish()
    hook = project.remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    with pytest.raises(ValueError, match="main refused the push") as refused:
        project.merge.merge(task_id, "boss", folder=project.root)
    assert str(refused.value).endswith("then run this command again.")
    assert head in str(refused.value)
    assert project.pull(task_id)["state"] == "ready"


def test_an_agent_cannot_set_merge_check(project: Project) -> None:
    from agentplane.services.roles import change_setting

    with (
        write_connection(project.state) as conn,
        pytest.raises(PermissionError, match=r"merge\.check"),
    ):
        change_setting(conn, "merge.check", "true", human_via=None, now=NOW)


def test_merge_check_runs_with_no_shell(project: Project, tmp_path: Path) -> None:
    task_id, _head = project.finish()
    marker = tmp_path / "pwned"
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "merge.check", f"true; touch {marker}", now=NOW)
    with pytest.raises(ValueError, match=r"could not start|combined check"):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert not marker.exists()


def test_the_check_stops_at_the_time_limit(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head = project.finish()
    monkeypatch.setattr(merge_mod, "CHECK_TIMEOUT_S", 1)
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "merge.check", "sleep 5", now=NOW)
    with pytest.raises(ValueError, match="time limit"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_a_pull_request_that_does_not_target_main_is_refused(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head = project.finish()
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text("#!/bin/sh\necho develop\n", encoding="utf-8")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    with pytest.raises(ValueError, match="does not target main"):
        project.merge.merge(task_id, "boss", folder=project.root)


def _write_check(project: Project, body: str) -> None:
    script = project.base / "check.py"
    script.write_text(body, encoding="utf-8")
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "merge.check", f"{sys.executable} {script}", now=NOW)


def test_a_check_that_commits_does_not_put_that_commit_in_main(project: Project) -> None:
    task_id, _head = project.finish()
    _write_check(
        project,
        "import subprocess\n"
        "from pathlib import Path\n"
        "Path('extra.txt').write_text('x')\n"
        "subprocess.run(['git', 'add', '-A'], check=True)\n"
        "subprocess.run(\n"
        "    ['git', '-c', 'user.name=c', '-c', 'user.email=c@c.local',\n"
        "     '-c', 'commit.gpgsign=false', 'commit', '-qm', 'extra'],\n"
        "    check=True,\n"
        ")\n",
    )
    with pytest.raises(ValueError, match="changed the trial merge"):
        project.merge.merge(task_id, "boss", folder=project.root)
    _git(project.root, "fetch", "-q", "origin")
    names = _git(project.root, "ls-tree", "-r", "--name-only", "origin/main")
    assert "extra.txt" not in names
    assert project.pull(task_id)["state"] == "ready"


def test_a_check_that_rewrites_history_cannot_rewrite_main(project: Project) -> None:
    task_id, _head = project.finish()
    before = _git(project.root, "rev-parse", "origin/main")
    _write_check(
        project,
        "import subprocess\n"
        "subprocess.run(['git', 'checkout', '-q', '--orphan', 'rewritten'], check=True)\n"
        "subprocess.run(\n"
        "    ['git', '-c', 'user.name=c', '-c', 'user.email=c@c.local',\n"
        "     '-c', 'commit.gpgsign=false', 'commit', '-qm', 'rewritten'],\n"
        "    check=True,\n"
        ")\n",
    )
    with pytest.raises(ValueError, match="changed the trial merge"):
        project.merge.merge(task_id, "boss", folder=project.root)
    _git(project.root, "fetch", "-q", "origin")
    kept = subprocess.run(  # noqa: S603
        [  # noqa: S607
            "git",
            "-C",
            str(project.root),
            "merge-base",
            "--is-ancestor",
            before,
            "origin/main",
        ],
        check=False,
    )
    assert kept.returncode == 0


def test_an_unknown_pull_request_target_is_refused(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head = project.finish()
    monkeypatch.setattr(merge_mod.shutil, "which", lambda _name: None)
    with pytest.raises(ValueError, match="targets main"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_a_moved_branch_is_refused_when_the_pull_ref_is_missing(project: Project) -> None:
    task_id, _head = project.finish()
    _git(project.root, "push", "-q", "origin", ":refs/pull/1/head")
    _git(project.root, "checkout", "-q", "feat")
    project.write("src/app/a.py", "moved\n")
    moved = project.commit("moved")
    _git(project.root, "push", "-q", "-f", "origin", f"{moved}:refs/heads/feat")
    with pytest.raises(ValueError, match="moved"):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert project.task(task_id)["state"] == "in_progress"


def test_the_time_limit_stops_the_check_children(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head = project.finish()
    mark = project.base / "still-running"
    child = f"import time, pathlib; time.sleep(4); pathlib.Path({str(mark)!r}).write_text('x')"
    _write_check(
        project,
        f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {child!r}], check=False)\n",
    )
    monkeypatch.setattr(merge_mod, "CHECK_TIMEOUT_S", 1)
    with pytest.raises(ValueError, match="time limit"):
        project.merge.merge(task_id, "boss", folder=project.root)
    time.sleep(5)
    assert not mark.exists()


def test_a_failed_check_names_the_reason(project: Project) -> None:
    task_id, _head = project.finish()
    _write_check(project, "print('3 tests failed: cart total')\nraise SystemExit(1)\n")
    with pytest.raises(ValueError, match="cart total"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_gate_2_without_record_stores_the_linked_head(project: Project) -> None:
    task_id, head = project.finish()
    gate = [g for g in project.gates(task_id) if g["gate_type"] == "final_go_ahead"][-1]
    assert gate["payload"]["head_sha"] == head
    assert gate["payload"]["heads"]["1"] == head
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"


def test_merge_from_a_subfolder_uses_the_project_root(project: Project) -> None:
    task_id, _head = project.finish()
    assert project.merge.merge(task_id, "boss", folder=project.root / "src") == "merged"


def test_an_old_approval_can_be_recorded_after_a_host_merge(project: Project) -> None:
    from agentplane.storage.repositories import workflow as workflow_repo

    task_id, head = project.finish()
    gate = [g for g in project.gates(task_id) if g["gate_type"] == "final_go_ahead"][-1]
    with write_connection(project.state) as conn:
        workflow_repo.set_gate_payload(conn, str(gate["gate_id"]), "{}")
    with pytest.raises(ValueError, match="Merge this pull request on the host"):
        project.merge.merge(task_id, "boss", folder=project.root)
    _git(project.root, "checkout", "-q", "main")
    _git(project.root, "merge", "-q", "--no-ff", "--no-edit", head)
    _git(project.root, "push", "-q", "origin", "main")
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    assert project.pull(task_id)["state"] == "merged"


def test_an_old_gate_2_without_a_stored_head_is_refused(project: Project) -> None:
    from agentplane.storage.repositories import workflow as workflow_repo

    task_id, _head = project.finish()
    gate = [g for g in project.gates(task_id) if g["gate_type"] == "final_go_ahead"][-1]
    with write_connection(project.state) as conn:
        workflow_repo.set_gate_payload(conn, str(gate["gate_id"]), "{}")
    with pytest.raises(ValueError, match="Merge this pull request on the host"):
        project.merge.merge(task_id, "boss", folder=project.root)


def _install_host_gh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    base: str | None,
    state: str = "MERGED",
    merge_commit: bool = True,
) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    merge_line = ""
    if merge_commit:
        # What the host made last is the head of main.
        merge_line = (
            '  if [ "$a" = "mergeCommit" ]; then\n'
            "    git ls-remote origin refs/heads/main | awk '{print $1}'\n"
            "    exit 0\n"
            "  fi\n"
        )
    base_line = ""
    if base is not None:
        base_line = (
            '  if [ "$a" = "baseRefName" ] || [ "$a" = ".baseRefName" ]; then\n'
            f"    echo {base}\n"
            "    exit 0\n"
            "  fi\n"
        )
    gh.write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do\n'
        f'  if [ "$a" = "state" ] || [ "$a" = ".state" ]; then echo {state}; exit 0; fi\n'
        f"{base_line}"
        f"{merge_line}"
        '  if [ "$a" = "headRefOid" ] || [ "$a" = ".headRefOid" ]; then\n'
        "    git ls-remote origin refs/heads/feat | awk '{print $1}'\n"
        "    exit 0\n"
        "  fi\n"
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")


def _host(tmp_path: Path, project: Project) -> Path:
    """A second checkout that does what the host does."""
    host = tmp_path / "host"
    _git(tmp_path, "clone", "-q", str(project.remote), str(host))
    _git(host, "config", "user.name", "t")
    _git(host, "config", "user.email", "t@t.local")
    return host


def _host_commit(host: Path, name: str) -> None:
    (host / name).write_text(f"{name}\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-q", "-m", name)


def _push_pull_head(host: Path) -> None:
    _git(host, "push", "-q", "-f", "origin", "HEAD:refs/heads/feat", "HEAD:refs/pull/1/head")


def _update_branch(host: Path) -> None:
    """Main moves, then the host merges it into the pull request: the Update branch button."""
    _host_commit(host, "other.txt")
    _git(host, "push", "-q", "origin", "main")
    _git(host, "checkout", "-q", "-B", "feat", "origin/feat")
    _git(host, "merge", "-q", "--no-ff", "--no-edit", "main")
    _push_pull_head(host)


def _merge_on_host(host: Path, how: str, *commits: str) -> None:
    """Squash the pull request, or replay its commits, onto main."""
    _git(host, "checkout", "-q", "main")
    if how == "squash":
        _git(host, "merge", "-q", "--squash", "feat")
        _git(host, "commit", "-q", "-m", "squash")
    else:
        _git(host, "cherry-pick", *commits)
    _git(host, "push", "-q", "origin", "main")


def _not_recorded(project: Project, task_id: str) -> bool:
    finals = [g for g in project.gates(task_id) if g["gate_type"] == "final_go_ahead"]
    return project.pull(task_id)["state"] != "merged" and "merged" not in finals[-1]["payload"]


@pytest.mark.parametrize("how", ["squash", "rebase"])
@pytest.mark.parametrize(
    "texts",
    [("one\ntwo\n",), ("one\ntwo\n", "one\nthree\n")],
    ids=["one commit", "two commits on one line"],
)
def test_update_branch_then_a_host_merge_is_recorded(
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    texts: tuple[str, ...],
) -> None:
    task_id, head = project.finish(texts=texts)
    host = _host(tmp_path, project)
    _update_branch(host)
    _merge_on_host(host, how, *(f"{head}~{back}" for back in reversed(range(len(texts)))))
    _git(host, "push", "-q", "origin", ":refs/heads/feat")  # the host deletes the branch
    _install_host_gh(tmp_path, monkeypatch, base="main")

    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"

    assert project.task(task_id)["state"] == "done"
    assert project.pull(task_id)["state"] == "merged"
    finals = [g for g in project.gates(task_id) if g["gate_type"] == "final_go_ahead"]
    merged = finals[-1]["payload"]["merged"]
    assert merged["commit"] == _git(host, "rev-parse", "main")
    assert merged["head"] == head


def test_a_rebase_merge_that_drops_an_empty_commit_is_recorded(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, head = project.finish(texts=("one\ntwo\n", "one\ntwo\n", "one\nthree\n"))
    host = _host(tmp_path, project)
    _update_branch(host)
    _merge_on_host(host, "rebase", f"{head}~2", head)
    _install_host_gh(tmp_path, monkeypatch, base="main")

    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"


def test_a_file_added_after_approval_stays_refused_after_a_host_squash(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, head = project.finish()
    host = _host(tmp_path, project)
    _update_branch(host)
    _host_commit(host, "extra.txt")
    _push_pull_head(host)
    _merge_on_host(host, "squash", head)
    _install_host_gh(tmp_path, monkeypatch, base="main")

    with pytest.raises(ValueError, match="moved"):
        project.merge.merge(task_id, "boss", folder=project.root)

    assert project.task(task_id)["state"] == "in_progress"
    assert _not_recorded(project, task_id)


def test_a_rebase_merge_of_a_rewritten_branch_with_an_added_file_is_not_recorded(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commit before the last replayed one already holds the added file."""
    task_id, head = project.finish()
    host = _host(tmp_path, project)
    _git(host, "checkout", "-q", "-B", "feat", "main")
    _host_commit(host, "extra.txt")
    _git(host, "cherry-pick", head)
    _push_pull_head(host)
    _git(host, "checkout", "-q", "main")
    _host_commit(host, "other.txt")
    _git(host, "cherry-pick", "feat~1", "feat")
    _git(host, "push", "-q", "origin", "main")
    _install_host_gh(tmp_path, monkeypatch, base="main")

    with pytest.raises(ValueError, match="moved"):
        project.merge.merge(task_id, "boss", folder=project.root)

    assert _not_recorded(project, task_id)


@pytest.mark.parametrize("why", ["no merge commit", "main holds more than was approved"])
def test_a_host_merge_that_cannot_be_compared_is_refused_and_changes_nothing(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    task_id, head = project.finish()
    host = _host(tmp_path, project)
    _update_branch(host)
    _merge_on_host(host, "squash", head)
    if why == "main holds more than was approved":
        (host / "extra.txt").write_text("put in by the merge\n", encoding="utf-8")
        _git(host, "add", "-A")
        _git(host, "commit", "-q", "--amend", "--no-edit")
        _git(host, "push", "-q", "-f", "origin", "main")
    _install_host_gh(tmp_path, monkeypatch, base="main", merge_commit=why != "no merge commit")

    with pytest.raises(ValueError, match="could not be shown"):
        project.merge.merge(task_id, "boss", folder=project.root)

    assert project.task(task_id)["state"] == "done"
    assert _not_recorded(project, task_id)
    assert not _ordered(project, task_id, "worker")


def test_a_host_merge_into_another_branch_is_not_recorded(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head = project.finish()
    _install_host_gh(tmp_path, monkeypatch, base="develop")
    with pytest.raises(ValueError, match="does not target main"):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert project.pull(task_id)["state"] == "ready"


def test_an_unreadable_host_base_is_not_recorded_from_the_host_state(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head = project.finish()
    _install_host_gh(tmp_path, monkeypatch, base=None)
    with pytest.raises(ValueError, match="targets main"):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert project.pull(task_id)["state"] == "ready"


def test_merge_from_another_thread_does_not_need_the_main_thread(project: Project) -> None:
    task_id, _head = project.finish()
    result: list[object] = []

    def run() -> None:
        result.append(project.merge.merge(task_id, "boss", folder=project.root))

    worker = threading.Thread(target=run)
    worker.start()
    worker.join()
    assert result == ["merged"]
    assert project.pull(task_id)["state"] == "merged"


def test_a_missing_stop_handler_is_restored_safely(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head = project.finish()
    saved = {
        signum: signal.getsignal(signum)
        for signum in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", signal.SIGTERM))
    }
    monkeypatch.setattr(merge_mod.signal, "getsignal", lambda _signum: None)
    try:
        assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    finally:
        for signum, handler in saved.items():
            signal.signal(signum, handler)


def test_a_squash_merge_on_the_host_is_recorded_without_a_second_push(project: Project) -> None:
    task_id, head = project.finish()
    _git(project.root, "checkout", "-q", "main")
    _git(project.root, "merge", "-q", "--squash", head)
    _git(project.root, "commit", "-q", "-m", "squash")
    _git(project.root, "push", "-q", "origin", "main")
    before = _git(project.root, "rev-parse", "HEAD")
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    _git(project.root, "fetch", "-q", "origin")
    assert _git(project.root, "rev-parse", "origin/main") == before
    assert project.pull(task_id)["state"] == "merged"


def test_plain_git_without_gh_names_the_next_step_and_records_after_a_host_merge(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, head = project.finish()
    monkeypatch.setattr(merge_mod.shutil, "which", lambda _name: None)
    with pytest.raises(ValueError, match="run this command again"):
        project.merge.merge(task_id, "boss", folder=project.root)
    _git(project.root, "checkout", "-q", "main")
    _git(project.root, "merge", "-q", "--no-ff", "--no-edit", head)
    _git(project.root, "push", "-q", "origin", "main")
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    assert project.pull(task_id)["state"] == "merged"


def test_a_check_that_prints_non_utf8_still_passes_or_names_the_reason(project: Project) -> None:
    task_id, _head = project.finish()
    _write_check(project, "import sys\nsys.stdout.buffer.write(b'ok\\xff')\n")
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"


def test_a_failing_check_with_non_utf8_still_names_the_reason(project: Project) -> None:
    task_id, _head = project.finish()
    _write_check(
        project,
        "import sys\nsys.stdout.buffer.write(b'3 tests failed\\xff')\nraise SystemExit(1)\n",
    )
    with pytest.raises(ValueError, match="3 tests failed"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_a_check_that_cannot_be_run_is_refused_in_plain_words(project: Project) -> None:
    task_id, _head = project.finish()
    script = project.base / "norun.sh"
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    script.chmod(0o644)
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "merge.check", str(script), now=NOW)
    with pytest.raises(ValueError, match="permission denied"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_a_broken_quote_in_merge_check_is_refused_in_plain_words(project: Project) -> None:
    task_id, _head = project.finish()
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "merge.check", 'echo "oops', now=NOW)
    with pytest.raises(ValueError, match="could not be read"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_two_open_pull_requests_are_refused(project: Project) -> None:
    task_id, head = project.finish()
    project.pulls.link(task_id, 2, by="worker", title="Other", head_sha=head, state="ready")
    with pytest.raises(ValueError, match="2 open pull requests"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_a_second_run_after_success_says_it_is_merged_already(project: Project) -> None:
    task_id, _head = project.finish()
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged already"


def test_the_master_size_check_uses_the_approved_commit_not_the_task(
    project: Project,
) -> None:
    from agentplane.services import work_size as sizes

    task = project.wf.create_task("Wide", "d", for_you=FOR_YOU, created_by="boss")
    task_id = str(task["task_id"])
    project.wf.assign_task(
        task_id, "worker", reviewer="critic", qa_agent="tester", assigned_by="boss"
    )
    planned = project.wf.submit_plan(
        task_id,
        "worker",
        summary="change the one file",
        steps=["change it"],
        inputs=["src/app/a.py"],
        outputs=["src/app/a.py"],
        test_plan=["the tests pass"],
        files_to_touch=["src/app/a.py"],
        risks=plain_risks(),
        parts=plain_parts(),
    )
    project.wf.decide_gate(planned["gate"]["gate_id"], decision="approved", decided_by="human")
    _git(project.root, "checkout", "-q", "-b", "wide")
    project.write("src/app/a.py", "one\n" + "\n".join(f"line {n}" for n in range(505)))
    head = project.commit("wide")
    project.publish(head)
    project.wf.submit_work(
        task_id,
        "worker",
        summary="done",
        changed_files=["src/app/a.py"],
        test_summary="pytest: 1 passed",
        knowledge={"candidates": [], "none_reason": "Nothing new.", "used": []},
        folder=project.root,
    )
    project.pulls.link(task_id, 1, by="worker", title="Wide", head_sha=head, state="ready")
    for who, kind in (("critic", "code_review"), ("tester", "qa_test")):
        project.wf.submit_review(
            task_id, who, kind=kind, verdict="pass", summary="ran it", head_sha=head
        )
    project.pulls.link(task_id, 1, by="tester", ci="pass")
    project.pulls.verdict(task_id, 1, verdict="PASS", head_sha=head, by="tester")
    pending = [g for g in project.gates(task_id) if g["status"] == "pending"]
    project.wf.decide_gate(
        pending[-1]["gate_id"],
        decision="approved",
        decided_by="human",
        expected_head_sha=head,
    )
    _git(project.root, "checkout", "-q", "main")
    listed = next(
        row
        for row in project.wf.list_tasks(state=None, assignee=None, goal_id=None, limit=20)
        if row["task_id"] == task_id
    )
    commit_size = sizes.of_commit(project.state, task_id, head)
    assert commit_size is not None and commit_size["size"] == "big"
    assert listed["size"]["size"] == "small"
    with pytest.raises(ValueError, match="Big"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_the_master_cannot_merge_big_work_or_its_own(project: Project) -> None:
    task_id, _head = project.finish()
    project.write("src/app/a.py", "one\n" + "\n".join(f"line {n}" for n in range(400)))
    big = project.commit("big")
    project.publish(big)
    project.pulls.link(task_id, 1, by="worker", title="Change a", head_sha=big, state="ready")
    project.pulls.link(task_id, 1, by="tester", ci="pass")
    project.pulls.verdict(task_id, 1, verdict="PASS", head_sha=big, by="tester")
    gate = [g for g in project.gates(task_id) if g["gate_type"] == "final_go_ahead"][-1]
    with write_connection(project.state) as conn:
        from agentplane.storage.repositories import workflow as workflow_repo

        workflow_repo.set_gate_payload(
            conn, str(gate["gate_id"]), f'{{"head_sha": "{big}", "heads": {{"1": "{big}"}}}}'
        )
    with pytest.raises(ValueError, match="Big"):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert (
        project.merge.merge(task_id, "human", folder=project.root, human_at_terminal=True)
        == "merged"
    )


def test_the_master_cannot_merge_its_own_work(project: Project) -> None:
    task = project.wf.create_task("Own", "d", for_you=FOR_YOU, created_by="boss")
    task_id = str(task["task_id"])
    project.wf.assign_task(
        task_id, "boss", reviewer="critic", qa_agent="tester", assigned_by="boss"
    )
    planned = project.wf.submit_plan(
        task_id,
        "boss",
        summary="change the one file",
        steps=["change it"],
        inputs=["src/app/a.py"],
        outputs=["src/app/a.py"],
        test_plan=["the tests pass"],
        files_to_touch=["src/app/a.py"],
        risks=plain_risks(),
        parts=plain_parts(),
    )
    project.wf.decide_gate(planned["gate"]["gate_id"], decision="approved", decided_by="human")
    _git(project.root, "checkout", "-q", "-b", "own")
    project.write("src/app/a.py", "own\n")
    head = project.commit("own")
    _git(project.root, "push", "-q", "-f", "origin", f"{head}:refs/pull/1/head")
    _git(project.root, "push", "-q", "-f", "origin", f"{head}:refs/heads/feat")
    project.wf.submit_work(
        task_id,
        "boss",
        summary="done",
        changed_files=["src/app/a.py"],
        test_summary="pytest: 1 passed",
        knowledge={"candidates": [], "none_reason": "Nothing new.", "used": []},
    )
    project.pulls.link(task_id, 1, by="boss", title="Own", head_sha=head, state="ready")
    for who, kind in (("critic", "code_review"), ("tester", "qa_test")):
        project.wf.submit_review(
            task_id, who, kind=kind, verdict="pass", summary="ran it", head_sha=head
        )
    project.pulls.link(task_id, 1, by="tester", ci="pass")
    project.pulls.verdict(task_id, 1, verdict="PASS", head_sha=head, by="tester")
    pending = [g for g in project.gates(task_id) if g["status"] == "pending"]
    project.wf.decide_gate(
        pending[-1]["gate_id"],
        decision="approved",
        decided_by="human",
        expected_head_sha=head,
    )
    _git(project.root, "checkout", "-q", "main")
    with pytest.raises(ValueError, match="own work"):
        project.merge.merge(task_id, "boss", folder=project.root)


def test_interrupt_stops_the_check_and_frees_the_lock(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _head = project.finish()
    _write_check(project, "import time\ntime.sleep(30)\n")

    def boom(*_a: object, **_k: object) -> tuple[bytes, bytes]:
        raise KeyboardInterrupt

    monkeypatch.setattr(merge_mod.subprocess.Popen, "communicate", boom)
    with pytest.raises(KeyboardInterrupt):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert merge_mod._lock_held(project.state) is False


def _ordered(project: Project, task_id: str, worker: str) -> bool:
    with read_connection(project.state) as conn:
        threads = talk_repo.list_threads(
            conn, agent_id=worker, status="open", kind="order", limit=20
        )
    return any(thread.get("ref_id") == task_id for thread in threads)


def _hand_in_again(project: Project, task_id: str, text: str) -> str:
    _git(project.root, "checkout", "-q", "feat")
    if text:
        project.write("src/app/a.py", text)
        head = project.commit("fix")
    else:
        _git(project.root, "commit", "-q", "--allow-empty", "-m", "same content")
        head = _git(project.root, "rev-parse", "HEAD")
    project.publish(head)
    project.wf.submit_work(
        task_id,
        "worker",
        summary="fixed",
        changed_files=["src/app/a.py"],
        test_summary="pytest: 1 passed",
        knowledge={"candidates": [], "none_reason": "Nothing new.", "used": []},
    )
    project.pulls.link(task_id, 1, by="worker", title="Change a", head_sha=head, state="ready")
    return head


def test_a_reopened_task_needs_a_new_test_and_gate_2_when_content_changed(
    project: Project,
) -> None:
    task_id, old = project.finish()
    project.write("src/app/a.py", "one\ntwo\nthree\n")
    moved = project.commit("moved")
    project.publish(moved)
    with pytest.raises(ValueError, match="moved"):
        project.merge.merge(task_id, "boss", folder=project.root)
    head = _hand_in_again(project, task_id, "one\ntwo\nthree\n")
    assert project.task(task_id)["state"] == "in_review"
    for who, kind in (("critic", "code_review"), ("tester", "qa_test")):
        project.wf.submit_review(
            task_id, who, kind=kind, verdict="pass", summary="ran it", head_sha=head
        )
    project.pulls.link(task_id, 1, by="tester", ci="pass")
    project.pulls.verdict(task_id, 1, verdict="PASS", head_sha=head, by="tester")
    assert project.task(task_id)["state"] == "final_gate"
    pending = [gate for gate in project.gates(task_id) if gate["status"] == "pending"]
    assert pending[-1]["payload"]["since_head"] == old
    assert "src/app/a.py" in pending[-1]["payload"]["difference"]


def test_unchanged_content_after_a_reopen_keeps_the_old_gate_2(project: Project) -> None:
    task_id, _head = project.finish()
    project.write("src/app/a.py", "conflict\n")
    project.commit("main moved first")
    _git(project.root, "push", "-q", "origin", "main")
    with pytest.raises(ValueError, match="conflicted"):
        project.merge.merge(task_id, "boss", folder=project.root)
    head = _hand_in_again(project, task_id, "")
    for who, kind in (("critic", "code_review"), ("tester", "qa_test")):
        project.wf.submit_review(
            task_id, who, kind=kind, verdict="pass", summary="ran it", head_sha=head
        )
    project.pulls.link(task_id, 1, by="tester", ci="pass")
    project.pulls.verdict(task_id, 1, verdict="PASS", head_sha=head, by="tester")
    assert project.task(task_id)["state"] == "done"


def test_merge_check_runs_on_main_after_the_merge(project: Project, tmp_path: Path) -> None:
    task_id, _head = project.finish()
    counter = tmp_path / "runs"
    script = tmp_path / "check.py"
    script.write_text(
        "from pathlib import Path\n"
        f"p = Path({str(counter)!r})\n"
        "n = int(p.read_text()) if p.exists() else 0\n"
        "p.write_text(str(n + 1))\n",
        encoding="utf-8",
    )
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "merge.check", f"{sys.executable} {script}", now=NOW)
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    assert counter.read_text(encoding="utf-8") == "2"


def test_a_failed_check_on_main_orders_a_revert_and_switches_the_permission_off(
    project: Project, tmp_path: Path
) -> None:
    task_id, head = project.finish()
    counter = tmp_path / "runs"
    script = tmp_path / "check.py"
    script.write_text(
        "from pathlib import Path\n"
        "import sys\n"
        f"p = Path({str(counter)!r})\n"
        "n = int(p.read_text()) if p.exists() else 0\n"
        "p.write_text(str(n + 1))\n"
        "sys.exit(0 if n == 0 else 1)\n",
        encoding="utf-8",
    )
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "merge.check", f"{sys.executable} {script}", now=NOW)
    with pytest.raises(ValueError, match="Main failed its check"):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert project.pull(task_id)["state"] == "merged"
    assert project.task(task_id)["state"] == "done"
    _git(project.root, "fetch", "-q", "origin")
    assert _git(project.root, "merge-base", "--is-ancestor", head, "origin/main") == ""
    with read_connection(project.state) as conn:
        assert settings.get_setting(conn, "master.permission") == "off"
    assert _ordered(project, task_id, "worker")
    with read_connection(project.state) as conn:
        did = master_gate.master_did(conn, [project.task(task_id)], now=project.wf._clock())
    merge = next(item for item in did if item["what"] == "merge")
    assert merge["can_send_back"] is False


def test_merge_refuses_when_the_host_squash_merged_a_moved_head(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, head = project.finish()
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
    _git(other, "push", "-q", "origin", "main")
    _install_host_gh(tmp_path, monkeypatch, base="main")
    with pytest.raises(ValueError, match="moved"):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert project.task(task_id)["state"] == "in_progress"
    assert project.pull(task_id)["state"] != "merged"
    assert head != moved


def test_a_worker_cannot_reopen_finished_work_by_running_merge(project: Project) -> None:
    task_id, head = project.finish()
    _git(project.root, "checkout", "-q", "feat")
    project.write("src/app/a.py", "one\ntwo\nthree\n")
    moved = project.commit("moved")
    project.publish(moved)
    _git(project.root, "checkout", "-q", "main")
    project.pulls.link(task_id, 1, by="worker", head_sha=moved)
    with pytest.raises(ValueError, match="may not merge") as refused:
        project.merge.merge(task_id, "worker", folder=project.root)
    assert "goes back to its worker" not in str(refused.value)
    assert project.task(task_id)["state"] == "done"
    assert not _ordered(project, task_id, "worker")
    assert head != moved


def test_revert_after_a_later_merge_undoes_only_this_task(project: Project) -> None:
    task_id, _head = project.finish()
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    _git(project.root, "fetch", "-q", "origin")
    _git(project.root, "checkout", "-q", "main")
    _git(project.root, "reset", "-q", "--hard", "origin/main")
    _git(project.root, "checkout", "-q", "-b", "other")
    project.write("src/app/other.py", "another task\n")
    project.commit("another task")
    _git(project.root, "checkout", "-q", "main")
    _git(project.root, "merge", "-q", "--no-ff", "-m", "Merge pull request #2", "other")
    _git(project.root, "push", "-q", "origin", "main")
    out = project.merge.open_revert(task_id, "human", folder=project.root)
    _git(project.root, "fetch", "-q", "origin")
    changed = _git(project.root, "diff", "--name-status", "origin/main", f"origin/{out['branch']}")
    assert "src/app/a.py" in changed
    assert "src/app/other.py" not in changed
    _git(project.root, "checkout", "-q", "-B", "check-revert", f"origin/{out['branch']}")
    assert (project.root / "src/app/other.py").read_text(encoding="utf-8") == "another task\n"
    assert (project.root / "src/app/a.py").read_text(encoding="utf-8") == "one\n"


def test_same_content_new_commit_updates_the_approved_head(project: Project) -> None:
    task_id, head = project.finish()
    _git(project.root, "checkout", "-q", "feat")
    _git(project.root, "commit", "-q", "--allow-empty", "-m", "empty")
    new = _git(project.root, "rev-parse", "HEAD")
    project.publish(new)
    _git(project.root, "checkout", "-q", "main")
    project.pulls.link(task_id, 1, by="worker", head_sha=new)
    with pytest.raises(ValueError, match="moved"):
        project.merge.merge(task_id, "boss", folder=project.root)
    assert project.task(task_id)["state"] == "in_progress"
    _git(project.root, "checkout", "-q", "feat")
    project.wf.submit_work(
        task_id,
        "worker",
        summary="done",
        changed_files=["src/app/a.py"],
        test_summary="pytest: 1 passed",
        knowledge={"candidates": [], "none_reason": "Nothing new.", "used": []},
    )
    _git(project.root, "checkout", "-q", "main")
    for who, kind in (("critic", "code_review"), ("tester", "qa_test")):
        project.wf.submit_review(
            task_id, who, kind=kind, verdict="pass", summary="ran it", head_sha=new
        )
    project.pulls.link(task_id, 1, by="tester", ci="pass")
    project.pulls.verdict(task_id, 1, verdict="PASS", head_sha=new, by="tester")
    assert project.task(task_id)["state"] == "done"
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    assert new != head


def test_revert_after_a_later_plain_commit_undoes_only_this_task(project: Project) -> None:
    task_id, _head = project.finish()
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    _git(project.root, "fetch", "-q", "origin")
    _git(project.root, "checkout", "-q", "main")
    _git(project.root, "reset", "-q", "--hard", "origin/main")
    project.write("src/app/other.py", "someone else's later work\n")
    project.commit("later work by someone else")
    _git(project.root, "push", "-q", "origin", "main")
    out = project.merge.open_revert(task_id, "human", folder=project.root)
    _git(project.root, "fetch", "-q", "origin")
    changed = _git(project.root, "diff", "--name-status", "origin/main", f"origin/{out['branch']}")
    assert "src/app/a.py" in changed
    assert "src/app/other.py" not in changed
    author = _git(project.root, "log", "-1", "--format=%an %ae", f"origin/{out['branch']}")
    assert author == "t t@t.local"


def test_revert_of_a_two_commit_pull_request_undoes_both_commits(project: Project) -> None:
    task_id, head = project.finish()
    _git(project.root, "checkout", "-q", "feat")
    project.write("src/app/a.py", "one\ntwo\nthree\n")
    second = project.commit("second")
    project.publish(second)
    _git(project.root, "checkout", "-q", "main")
    project.pulls.link(task_id, 1, by="worker", head_sha=second)
    with pytest.raises(ValueError, match="moved"):
        project.merge.merge(task_id, "boss", folder=project.root)
    _git(project.root, "checkout", "-q", "feat")
    project.wf.submit_work(
        task_id,
        "worker",
        summary="done",
        changed_files=["src/app/a.py"],
        test_summary="pytest: 1 passed",
        knowledge={"candidates": [], "none_reason": "Nothing new.", "used": []},
    )
    _git(project.root, "checkout", "-q", "main")
    for who, kind in (("critic", "code_review"), ("tester", "qa_test")):
        project.wf.submit_review(
            task_id, who, kind=kind, verdict="pass", summary="ran it", head_sha=second
        )
    project.pulls.link(task_id, 1, by="tester", ci="pass")
    project.pulls.verdict(task_id, 1, verdict="PASS", head_sha=second, by="tester")
    pending = [gate for gate in project.gates(task_id) if gate["status"] == "pending"]
    project.wf.decide_gate(
        pending[-1]["gate_id"],
        decision="approved",
        decided_by="human",
        expected_head_sha=second,
    )
    assert project.merge.merge(task_id, "boss", folder=project.root) == "merged"
    _git(project.root, "fetch", "-q", "origin")
    _git(project.root, "checkout", "-q", "main")
    _git(project.root, "reset", "-q", "--hard", "origin/main")
    project.write("src/app/other.py", "later\n")
    project.commit("later")
    _git(project.root, "push", "-q", "origin", "main")
    out = project.merge.open_revert(task_id, "human", folder=project.root)
    _git(project.root, "fetch", "-q", "origin")
    _git(project.root, "checkout", "-q", "-B", "check-revert", f"origin/{out['branch']}")
    assert (project.root / "src/app/a.py").read_text(encoding="utf-8") == "one\n"
    assert (project.root / "src/app/other.py").read_text(encoding="utf-8") == "later\n"
    assert second != head


def test_revert_after_a_rebase_merge_undoes_every_commit(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, first = project.finish()
    _git(project.root, "checkout", "-q", "feat")
    project.write("src/app/a.py", "one\ntwo\nthree\n")
    second = project.commit("second")
    project.publish(second)
    _git(project.root, "checkout", "-q", "main")
    project.pulls.link(task_id, 1, by="worker", head_sha=second)
    with pytest.raises(ValueError, match="moved"):
        project.merge.merge(task_id, "boss", folder=project.root)
    _git(project.root, "checkout", "-q", "feat")
    project.wf.submit_work(
        task_id,
        "worker",
        summary="done",
        changed_files=["src/app/a.py"],
        test_summary="pytest: 1 passed",
        knowledge={"candidates": [], "none_reason": "Nothing new.", "used": []},
    )
    _git(project.root, "checkout", "-q", "main")
    for who, kind in (("critic", "code_review"), ("tester", "qa_test")):
        project.wf.submit_review(
            task_id, who, kind=kind, verdict="pass", summary="ran it", head_sha=second
        )
    project.pulls.link(task_id, 1, by="tester", ci="pass")
    project.pulls.verdict(task_id, 1, verdict="PASS", head_sha=second, by="tester")
    pending = [gate for gate in project.gates(task_id) if gate["status"] == "pending"]
    project.wf.decide_gate(
        pending[-1]["gate_id"],
        decision="approved",
        decided_by="human",
        expected_head_sha=second,
    )
    _git(project.root, "fetch", "-q", "origin")
    _git(project.root, "checkout", "-q", "-B", "main", "origin/main")
    _git(project.root, "cherry-pick", first)
    _git(project.root, "cherry-pick", second)
    landed = _git(project.root, "rev-parse", "HEAD")
    _git(project.root, "push", "-q", "origin", "main")
    project.write("src/app/other.py", "later\n")
    project.commit("later")
    _git(project.root, "push", "-q", "origin", "main")
    project.pulls.mark_merged(task_id, 1, by="human")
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
        '  if [ "$a" = "mergeCommit" ] || [ "$a" = ".mergeCommit.oid" ]; then\n'
        f"    echo {landed}; exit 0\n"
        "  fi\n"
        '  if [ "$a" = "commits" ] || [ "$a" = ".commits[].oid" ]; then\n'
        f"    echo {first}; echo {second}; exit 0\n"
        "  fi\n"
        "done\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    out = project.merge.open_revert(task_id, "human", folder=project.root)
    _git(project.root, "fetch", "-q", "origin")
    _git(project.root, "checkout", "-q", "-B", "check-revert", f"origin/{out['branch']}")
    assert (project.root / "src/app/a.py").read_text(encoding="utf-8") == "one\n"
    assert (project.root / "src/app/other.py").read_text(encoding="utf-8") == "later\n"


def test_revert_after_a_squash_merge_undoes_the_squash_commit(project: Project) -> None:
    task_id, head = project.finish()
    _git(project.root, "checkout", "-q", "main")
    _git(project.root, "merge", "-q", "--squash", head)
    squash = project.commit("squash merge")
    _git(project.root, "push", "-q", "origin", "main")
    project.pulls.mark_merged(task_id, 1, by="boss")
    out = project.merge.open_revert(task_id, "human", folder=project.root)
    assert out["commit"] == squash
    _git(project.root, "fetch", "-q", "origin")
    _git(project.root, "checkout", "-q", "-B", "check-revert", f"origin/{out['branch']}")
    assert (project.root / "src/app/a.py").read_text(encoding="utf-8") == "one\n"


def test_revert_refuses_when_the_merge_commit_is_not_sure(project: Project) -> None:
    task_id, _head = project.finish()
    project.pulls.mark_merged(task_id, 1, by="boss")
    with pytest.raises(ValueError, match="could not be found with certainty"):
        project.merge.open_revert(task_id, "human", folder=project.root)
