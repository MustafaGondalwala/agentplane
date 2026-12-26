"""Merge rules: each missing or failed fact is a refusal in plain words."""

from __future__ import annotations

from dataclasses import replace

from agentplane.domain.merge import Facts, refusals

HEAD = "a" * 40


def _ok(**changes: object) -> Facts:
    base = Facts(
        caller="boss",
        caller_is_human=False,
        caller_is_master=True,
        permission="approve_and_merge",
        has_git=True,
        has_pull=True,
        pull_number=1,
        pull_state="ready",
        pull_head=HEAD,
        targets_main=True,
        approved_head=HEAD,
        remote_head=HEAD,
        qa_verdict="PASS",
        qa_head_sha=HEAD,
        qa_by="tester",
        ci_status="pass",
        ci_required=True,
        tasks_done=True,
        merge_check="true",
        lock_held=False,
        open_pull_count=1,
        already_merged=False,
        master_own_work=False,
        work_size="small",
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def test_every_check_passing_gives_no_refusal() -> None:
    assert refusals(_ok()) == []


def test_a_missing_fact_is_a_refusal() -> None:
    assert "The caller could not be read." in refusals(_ok(caller=None))
    assert "Whether this project has git could not be read." in refusals(_ok(has_git=None))
    assert "The pull request records could not be read." in refusals(_ok(has_pull=None))


def test_no_git_or_no_pull_request_leaves_the_merge_with_the_human() -> None:
    assert "This project has no git: the merge stays with the human." in refusals(
        _ok(has_git=False)
    )
    assert "This task has no pull request: the merge stays with the human." in refusals(
        _ok(has_pull=False)
    )


def test_the_master_needs_approve_and_merge() -> None:
    found = refusals(_ok(permission="approve"))
    assert "The master may not merge: the permission is not approve and merge." in found


def test_a_worker_is_refused() -> None:
    found = refusals(_ok(caller="worker", caller_is_master=False))
    assert "worker may not merge: only the human or the master may." in found


def test_the_human_may_merge_without_the_master_permission() -> None:
    human = _ok(caller="human", caller_is_human=True, caller_is_master=False, permission="off")
    assert refusals(human) == []


def test_a_task_that_is_not_done_is_refused() -> None:
    assert "A task this pull request names is not done after Gate 2." in refusals(
        _ok(tasks_done=False)
    )


def test_a_draft_is_refused() -> None:
    assert "Pull request #1 is still a draft." in refusals(_ok(pull_state="draft"))
    assert "Whether pull request #1 targets main could not be read." in " ".join(
        refusals(_ok(targets_main=None))
    )


def test_a_pull_request_that_does_not_target_main_is_refused() -> None:
    assert "Pull request #1 does not target main." in refusals(_ok(targets_main=False))


def test_a_moved_head_is_refused_and_the_task_goes_back() -> None:
    found = refusals(_ok(remote_head="b" * 40))
    assert any("moved" in line and "goes back to its worker" in line for line in found)


def test_a_head_that_is_not_the_approved_commit_is_refused() -> None:
    found = refusals(_ok(pull_head="b" * 40, remote_head="b" * 40))
    assert any("not the commit approved at Gate 2" in line for line in found)


def test_a_missing_approved_commit_says_to_approve_gate_2_again() -> None:
    found = refusals(_ok(approved_head=None))
    assert any("Merge this pull request on the host" in line for line in found)


def test_a_missing_ready_mark_or_test_pass_is_refused() -> None:
    assert "Pull request #1 is not marked ready." in refusals(_ok(pull_state="closed"))
    assert "Pull request #1 has no test pass on the approved head." in refusals(
        _ok(qa_verdict="FAIL")
    )
    assert "Pull request #1 has no stored test pass." in refusals(_ok(qa_by=None))


def test_ci_must_be_green_unless_ci_is_switched_off() -> None:
    assert "Pull request #1 does not have green CI." in refusals(_ok(ci_status="pending"))
    assert refusals(_ok(ci_required=False, ci_status="pending")) == []
    assert "Pull request #1 has failing CI." in refusals(_ok(ci_required=False, ci_status="fail"))


def test_an_empty_merge_check_names_the_setting() -> None:
    assert "Set merge.check before merging: the setting is empty." in refusals(_ok(merge_check=""))


def test_a_held_lock_is_refused() -> None:
    assert "Another merge is running in this project." in refusals(_ok(lock_held=True))


def test_the_master_may_not_merge_big_or_own_work() -> None:
    found = refusals(_ok(work_size="big", work_size_reason="Big: 9 files"))
    assert any("Big:" in line for line in found)
    assert any("own work" in line for line in refusals(_ok(master_own_work=True)))
    human = _ok(
        caller="human",
        caller_is_human=True,
        caller_is_master=False,
        permission="off",
        work_size="big",
        master_own_work=True,
    )
    assert refusals(human) == []
    recorded = refusals(_ok(already_merged=True, work_size="big", master_own_work=True))
    assert recorded == ["This pull request is merged already."]


def test_two_open_pull_requests_are_named() -> None:
    found = refusals(_ok(open_pull_count=2, pull_number=None, pull_state=None))
    assert any("2 open pull requests" in line for line in found)


def test_an_unknown_target_names_the_next_step() -> None:
    found = refusals(_ok(targets_main=None))
    assert any("could not be read" in line and "run this command again" in line for line in found)
