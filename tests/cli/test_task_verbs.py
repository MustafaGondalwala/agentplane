"""``agentplane task`` write verbs. Gate decisions have no CLI command."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

from agentplane.cli.compose import build_daemon
from agentplane.cli.main import build_parser, main
from agentplane.cli.project import add_project, ensure_bearer_token
from agentplane.cli.task_verbs import evidence_lines
from agentplane.domain.workflow import evidence_refusal
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, settings


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "repo" / ".agentplane").mkdir(parents=True)
    with write_connection(tmp_path / "repo" / ".agentplane") as conn:
        agents.upsert_agent(
            conn,
            agent_id="master",
            role="coordination",
            tier="master",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now="2026-12-12T00:00:00+00:00",
        )
    return tmp_path / "repo"


def _run(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    *argv: str,
    env: dict[str, str] | None = None,
) -> tuple[int, Any]:
    cfg = str(repo.parent / "config.toml")
    rc = main(["--json", "--config", cfg, *argv], env=env or {}, cwd=repo)
    captured = capsys.readouterr()
    stream = captured.out if rc == 0 else captured.err
    if rc == 64:
        return rc, stream
    body = json.loads(stream[stream.index('{"project"') :])
    return rc, body["result"] if rc == 0 else body["error"]


def _plan_args(task_id: str) -> list[str]:
    one = json.dumps(["x"])
    return [
        "task",
        "submit-plan",
        "--id",
        task_id,
        "--summary",
        "add the module and its tests",
        "--steps-json",
        one,
        "--inputs-json",
        one,
        "--outputs-json",
        one,
        "--test-plan-json",
        one,
        "--files",
        "src/a.py",
        "--parts-json",
        json.dumps(plain_parts()),
        "--risks-json",
        json.dumps(plain_risks()),
    ]


def _planned_task(repo: Path, capsys: pytest.CaptureFixture[str]) -> tuple[str, str]:
    rc, task = _run(
        repo,
        capsys,
        "--as",
        "master",
        "task",
        "create",
        "--for-you",
        FOR_YOU,
        "--title",
        "T",
    )
    assert rc == 0, task
    tid = task["task_id"]
    rc, out = _run(
        repo, capsys, "--as", "master", "task", "assign", "--id", tid, "--assignee", "dev"
    )
    assert rc == 0, out
    rc, out = _run(repo, capsys, "--as", "dev", *_plan_args(tid))
    assert rc == 0, out
    assert out["validation"]["valid"], out["validation"]
    return tid, out["gate"]["gate_id"]


def test_the_cli_cannot_decide_a_gate(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tid, gate = _planned_task(repo, capsys)
    rc, _ = _run(repo, capsys, "task", "gate-decide", "--gate", gate, "--decision", "approved")
    assert rc == 64
    rc, task = _run(repo, capsys, "task", "show", "--id", tid)
    assert task["state"] == "plan_review"


def test_task_runs_from_create_to_final_gate(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for agent in ("rev", "qa"):
        rc, out = _run(repo, capsys, "agent", "register", "--id", agent, "--role", "coding")
        assert rc == 0, out
    # Only the human sets qa_agent, at a terminal; write the setting directly.
    with write_connection(repo / ".agentplane") as conn:
        settings.set_setting(conn, "qa_agent", "qa", now="2026-12-12T00:00:00+00:00")
    tid, gate = _planned_task(repo, capsys)
    # The human decides on the dashboard; stand in for that with the service.
    WorkflowEngine(repo / ".agentplane").decide_gate(gate, decision="approved")

    rc, out = _run(
        repo,
        capsys,
        "--as",
        "dev",
        "task",
        "submit-work",
        "--id",
        tid,
        "--summary",
        "done",
        "--files",
        "src/a.py",
        "--tests",
        "pytest: passed",
        "--knowledge-json",
        json.dumps({"candidates": [], "none_reason": "nothing new was learned"}),
    )
    assert rc == 0, out
    assert out["task"]["state"] == "in_review"

    for actor, verb in (("nobody", "submit-review"), ("rev", "submit-qa")):
        rc, out = _run(
            repo, capsys, "--as", actor, "task", verb, "--id", tid, "--verdict", "pass",
            "--summary", "ok",
        )  # fmt: skip
        assert rc != 0, out

    for actor, verb in (("rev", "submit-review"), ("qa", "submit-qa")):
        rc, out = _run(
            repo,
            capsys,
            "--as",
            actor,
            "task",
            verb,
            "--id",
            tid,
            "--verdict",
            "pass",
            "--summary",
            "ok",
        )
        assert rc == 0, out
    rc, gates = _run(repo, capsys, "task", "pending-gates")
    assert [g["gate_type"] for g in gates] == ["final_go_ahead"]


def test_write_verbs_need_an_identity_and_valid_json(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    rc, err = _run(
        repo,
        capsys,
        "task",
        "create",
        "--for-you",
        FOR_YOU,
        "--title",
        "T",
    )
    assert rc == 1
    assert "identity required" in err["message"]

    monkeypatch.setattr(sys, "stdin", io.StringIO())
    rc, err = _run(
        repo,
        capsys,
        "--as",
        "human",
        "task",
        "create",
        "--for-you",
        FOR_YOU,
        "--title",
        "T",
    )
    assert err["code"] == "forbidden"

    for bad in ("{", "{}"):
        assert _run(repo, capsys, *_plan_args("task_x"), "--risks-json", bad)[0] == 64
    for bad in ("[", "[]"):
        rc, _ = _run(
            repo,
            capsys,
            "task",
            "submit-work",
            "--id",
            "t",
            "--summary",
            "s",
            "--knowledge-json",
            bad,
        )
        assert rc == 64


@pytest.mark.parametrize("over_http", [False, True], ids=["sqlite", "daemon"])
def test_submit_plan_require_spec_exits_1_with_the_errors_or_opens_gate_1(
    repo: Path, capsys: pytest.CaptureFixture[str], over_http: bool
) -> None:
    (repo / "mod.py").write_text("def main() -> None:\n    pass\n", encoding="utf-8")
    state = repo / ".agentplane"
    flow = WorkflowEngine(state)
    tid = flow.create_task("Spec", "d", for_you=FOR_YOU)["task_id"]
    flow.assign_task(tid, "dev", assigned_by="human")
    cfg = repo.parent / "config.toml"
    runtime = build_daemon(port=0, config_path=cfg, interval_s=60.0)
    flags: list[str] = []
    if over_http:
        add_project(repo, project_id="demo", name="Demo", config_path=cfg)
        ensure_bearer_token(cfg, port=runtime.port)
        runtime.server.start_background()
        flags = ["--no-fallback"]

    def submit(where: str) -> tuple[int, Any]:
        step = {
            "file": "mod.py",
            "action": "test",
            "where": where,
            "what": "Cover it.",
            "how": "mod.py:1-2",
            "check": "pytest",
        }
        argv = [*flags, "--as", "dev", *_plan_args(tid), "--require-spec"]
        argv[argv.index("--steps-json") + 1] = json.dumps([step])
        argv[argv.index("--files") + 1] = "mod.py"
        return _run(repo, capsys, *argv)

    try:
        rc, error = submit("after `gone`")
        assert rc == 1
        assert error["code"] == "plan_refused"
        assert error["details"]["errors"] == ["step 1: where anchor not in the symbol map: gone"]
        assert "gone" in error["message"]

        rc, out = submit("after `main`")
        assert rc == 0, out
        assert out["plan"]["require_spec"] is True
        assert out["gate"]["status"] == "pending"
    finally:
        runtime.stop()


def test_work_sent_back_offers_the_reviewer_a_lesson(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc, out = _run(repo, capsys, "agent", "register", "--id", "rev", "--role", "coding")
    assert rc == 0, out
    tid, gate = _planned_task(repo, capsys)
    WorkflowEngine(repo / ".agentplane").decide_gate(gate, decision="approved")
    (repo / "notes.py").write_text("limit = 3\n", encoding="utf-8")
    work = (
        "--as", "dev", "task", "submit-work", "--id", tid, "--summary", "done", "--tests", "x: ok",
        "--knowledge-json", json.dumps({"candidates": [], "none_reason": "nothing new"}),
    )  # fmt: skip
    review = ("--as", "rev", "task", "submit-review", "--id", tid, "--summary")

    rc, first = _run(repo, capsys, *work)
    assert rc == 0, first
    assert "--lesson" not in json.dumps(first["next"])
    rc, out = _run(repo, capsys, *review, "no limit check", "--verdict", "fail")
    assert rc == 0, out
    rc, again = _run(repo, capsys, *work)
    assert rc == 0, again
    (line,) = [entry for entry in again["next"] if "submit-review" in entry]
    assert 'sent back before: "no limit check"' in line
    assert "propose a lesson" in line
    assert "--lesson" in line

    lesson = "WHEN you add a limit DO test one over it BECAUSE nobody does"
    rc, out = _run(
        repo, capsys, *review, "ok", "--verdict", "pass",
        "--lesson", lesson, "--at", "notes.py:1",
    )  # fmt: skip
    assert rc == 0, out
    bank = repo / ".agentplane" / "knowledge"
    assert out["lesson_proposed"] in (bank / "candidates.jsonl").read_text("utf-8")
    entries = bank / "entries.jsonl"
    assert not entries.is_file() or out["lesson_proposed"] not in entries.read_text("utf-8")


def test_the_next_line_tells_the_master_about_a_shared_file(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first, _ = _planned_task(repo, capsys)
    rc, task = _run(
        repo,
        capsys,
        "--as",
        "master",
        "task",
        "create",
        "--for-you",
        FOR_YOU,
        "--title",
        "Second",
    )
    assert rc == 0, task
    tid = task["task_id"]
    rc, out = _run(
        repo, capsys, "--as", "master", "task", "assign", "--id", tid, "--assignee", "dev"
    )
    assert rc == 0, out
    rc, out = _run(repo, capsys, "--as", "dev", *_plan_args(tid))
    assert rc == 0, out
    (line,) = [entry for entry in out["next"] if "approve Gate 1" in entry]
    assert f'Tell them too: "also in the open plan of {first} (T): src/a.py"' in line


@pytest.mark.parametrize(
    ("flags", "lines"),
    [
        (["--tests", "a: ok", "b: ok"], "a: ok\nb: ok"),
        (["--tests", "a: ok", "--tests", "b: ok"], "a: ok\nb: ok"),
        ([], ""),
    ],
)
def test_tests_takes_one_value_per_item(flags: list[str], lines: str) -> None:
    args = build_parser().parse_args(["task", "submit-work", "--id", "t", "--summary", "s", *flags])

    assert "\n".join(args.tests) == lines


def test_a_value_with_line_breaks_stays_one_item() -> None:
    folded = evidence_lines(["pytest: 3 passed\n  in 0.1s\nwarnings: none"])
    blank = evidence_lines(["pytest:\n\n3 passed", "init: ok", "fuzz: ok"])

    assert folded.count("\n") == 0
    assert evidence_refusal(["a", "b", "c"], folded) is not None
    assert blank == "pytest: 3 passed\ninit: ok\nfuzz: ok"
    assert evidence_refusal(["a", "b", "c"], blank) is None
    assert evidence_lines(["a: ok", "", "c: ok"]) == "a: ok\n\nc: ok"


def test_submit_plan_without_the_parts_is_refused_and_names_the_missing_part(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc, task = _run(
        repo,
        capsys,
        "--as",
        "master",
        "task",
        "create",
        "--for-you",
        FOR_YOU,
        "--title",
        "T",
    )
    assert rc == 0, task
    tid = task["task_id"]
    rc, out = _run(
        repo, capsys, "--as", "master", "task", "assign", "--id", tid, "--assignee", "dev"
    )
    assert rc == 0, out
    argv = _plan_args(tid)[: _plan_args(tid).index("--parts-json")]  # no parts, no risks
    rc, out = _run(repo, capsys, "--as", "dev", *argv)
    assert rc != 0
    assert "plan part missing: for_you" in json.dumps(out)


def test_submit_plan_with_the_parts_opens_gate_1(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, gate_id = _planned_task(repo, capsys)
    assert gate_id.startswith("gate_")


def test_create_without_for_you_is_refused(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for extra in ([], ["--for-you", "It edits serve.py."]):
        rc, err = _run(
            repo,
            capsys,
            "--as",
            "master",
            "task",
            "create",
            "--title",
            "T",
            *extra,
        )
        assert rc == 1
        assert "For you" in err["message"]


def test_a_repeated_files_flag_keeps_every_file(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc, task = _run(
        repo,
        capsys,
        "--as",
        "master",
        "task",
        "create",
        "--for-you",
        FOR_YOU,
        "--title",
        "T",
    )
    assert rc == 0, task
    tid = task["task_id"]
    rc, out = _run(
        repo, capsys, "--as", "master", "task", "assign", "--id", tid, "--assignee", "dev"
    )
    assert rc == 0, out
    rc, out = _run(repo, capsys, "--as", "dev", *_plan_args(tid), "--files", "changes/x.md")
    assert rc == 0, out
    assert out["plan"]["files_to_touch"] == ["src/a.py", "changes/x.md"]


def test_a_pass_for_a_head_github_no_longer_has_is_refused(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    old, new = "ba1ea90" + "0" * 33, "21a61c9" + "0" * 33
    gh = repo.parent / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f"""#!/bin/sh\necho '{{"headRefOid":"{new}"}}'\n""")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{gh.parent}{os.pathsep}{os.environ['PATH']}")

    def task_verb(actor: str, verb: str, *argv: str) -> tuple[int, Any]:
        return _run(repo, capsys, "--as", actor, "task", verb, "--id", tid, *argv)

    def link(head: str) -> None:
        argv = ("--number", "7", "--head", head, "--state", "ready", "--ci", "pass")
        rc, out = task_verb("dev", "link-pr", *argv)
        assert rc == 0, out

    for agent in ("rev", "qa"):
        rc, out = _run(repo, capsys, "agent", "register", "--id", agent, "--role", "coding")
        assert rc == 0, out
    with write_connection(repo / ".agentplane") as conn:
        settings.set_setting(conn, "qa_agent", "qa", now="2026-12-12T00:00:00+00:00")
    tid, gate = _planned_task(repo, capsys)
    WorkflowEngine(repo / ".agentplane").decide_gate(gate, decision="approved")
    rc, out = task_verb(
        "dev", "submit-work", "--summary", "done", "--files", "src/a.py", "--tests", "ok",
        "--knowledge-json", json.dumps({"candidates": [], "none_reason": "nothing new"}),
    )  # fmt: skip
    assert rc == 0, out

    link(old)  # the linked head was set back to the old one
    for verb, argv in (
        ("submit-qa", ("--verdict", "pass", "--summary", "ok", "--head", old)),
        ("pr-verdict", ("--number", "7", "--verdict", "PASS", "--head", old)),
    ):
        rc, out = task_verb("qa", verb, *argv)
        assert rc != 0 and f"at '{new}' on GitHub" in out["message"], out
    rc, out = task_verb("qa", "pr-verdict", "--number", "7", "--verdict", "FAIL", "--head", old)
    assert rc == 0, out

    link(new)
    rc, out = task_verb("qa", "submit-qa", "--verdict", "pass", "--summary", "ok", "--head", new)
    assert rc == 0, out

    gh.write_text("#!/bin/sh\nexit 1\n")  # gh cannot answer: the linked head alone decides
    link(old)
    rc, out = task_verb("qa", "pr-verdict", "--number", "7", "--verdict", "PASS", "--head", old)
    assert rc == 0, out


def test_submit_qa_pass_on_one_github_head_when_the_other_differs(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    head_a, head_b = "aaaaaaaa" + "0" * 32, "bbbbbbbb" + "0" * 32
    moved = "cccccccc" + "0" * 32
    gh = repo.parent / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(
        "#!/bin/sh\n"
        "num=\n"
        "prev=\n"
        'for arg in "$@"; do\n'
        '  if [ "$prev" = view ]; then num="$arg"; fi\n'
        '  prev="$arg"\n'
        "done\n"
        f'if [ "$num" = 7 ]; then echo \'{{"headRefOid":"{head_a}"}}\'; exit 0; fi\n'
        f'if [ "$num" = 8 ]; then echo \'{{"headRefOid":"{head_b}"}}\'; exit 0; fi\n'
        "exit 1\n"
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{gh.parent}{os.pathsep}{os.environ['PATH']}")

    def task_verb(actor: str, verb: str, *argv: str) -> tuple[int, Any]:
        return _run(repo, capsys, "--as", actor, "task", verb, "--id", tid, *argv)

    for agent in ("rev", "qa"):
        rc, out = _run(repo, capsys, "agent", "register", "--id", agent, "--role", "coding")
        assert rc == 0, out
    with write_connection(repo / ".agentplane") as conn:
        settings.set_setting(conn, "qa_agent", "qa", now="2026-12-12T00:00:00+00:00")
    tid, gate = _planned_task(repo, capsys)
    WorkflowEngine(repo / ".agentplane").decide_gate(gate, decision="approved")
    rc, out = task_verb(
        "dev", "submit-work", "--summary", "done", "--files", "src/a.py", "--tests", "ok",
        "--knowledge-json", json.dumps({"candidates": [], "none_reason": "nothing new"}),
    )  # fmt: skip
    assert rc == 0, out
    rc, out = task_verb("rev", "submit-review", "--verdict", "pass", "--summary", "ok")
    assert rc == 0, out

    rc, out = task_verb(
        "dev", "link-pr", "--number", "7", "--head", head_a, "--state", "ready", "--ci", "pass"
    )
    assert rc == 0, out
    rc, out = task_verb(
        "dev", "link-pr", "--number", "8", "--head", head_b, "--state", "ready", "--ci", "pass"
    )
    assert rc == 0, out

    rc, out = task_verb("qa", "submit-qa", "--verdict", "pass", "--summary", "ok", "--head", head_a)
    assert rc == 0, out

    gh.write_text(
        "#!/bin/sh\n"
        "num=\n"
        "prev=\n"
        'for arg in "$@"; do\n'
        '  if [ "$prev" = view ]; then num="$arg"; fi\n'
        '  prev="$arg"\n'
        "done\n"
        f'if [ "$num" = 7 ]; then echo \'{{"headRefOid":"{moved}"}}\'; exit 0; fi\n'
        f'if [ "$num" = 8 ]; then echo \'{{"headRefOid":"{head_b}"}}\'; exit 0; fi\n'
        "exit 1\n"
    )
    rc, out = task_verb("qa", "submit-qa", "--verdict", "pass", "--summary", "ok", "--head", head_a)
    assert rc != 0 and f"at '{moved}' on GitHub" in out["message"], out


def test_submit_qa_checks_github_when_the_linked_pr_has_no_recorded_head(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, wrong = "aaaaaaaa" + "0" * 32, "dddddddd" + "0" * 32
    gh = repo.parent / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f"""#!/bin/sh\necho '{{"headRefOid":"{real}"}}'\n""")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{gh.parent}{os.pathsep}{os.environ['PATH']}")

    def task_verb(actor: str, verb: str, *argv: str) -> tuple[int, Any]:
        return _run(repo, capsys, "--as", actor, "task", verb, "--id", tid, *argv)

    for agent in ("rev", "qa"):
        rc, out = _run(repo, capsys, "agent", "register", "--id", agent, "--role", "coding")
        assert rc == 0, out
    with write_connection(repo / ".agentplane") as conn:
        settings.set_setting(conn, "qa_agent", "qa", now="2026-12-12T00:00:00+00:00")
    tid, gate = _planned_task(repo, capsys)
    WorkflowEngine(repo / ".agentplane").decide_gate(gate, decision="approved")
    rc, out = task_verb(
        "dev", "submit-work", "--summary", "done", "--files", "src/a.py", "--tests", "ok",
        "--knowledge-json", json.dumps({"candidates": [], "none_reason": "nothing new"}),
    )  # fmt: skip
    assert rc == 0, out
    rc, out = task_verb("rev", "submit-review", "--verdict", "pass", "--summary", "ok")
    assert rc == 0, out
    rc, out = task_verb("dev", "link-pr", "--number", "7", "--state", "ready", "--ci", "pass")
    assert rc == 0, out

    rc, out = task_verb("qa", "submit-qa", "--verdict", "pass", "--summary", "ok", "--head", wrong)
    assert rc != 0 and f"at '{real}' on GitHub" in out["message"], out


def test_a_plan_needs_try_it_checks_and_shows_them_numbered(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc, task = _run(
        repo, capsys, "--as", "master", "task", "create", "--for-you", FOR_YOU, "--title", "T"
    )
    assert rc == 0, task
    tid = task["task_id"]
    rc, out = _run(
        repo, capsys, "--as", "master", "task", "assign", "--id", tid, "--assignee", "dev"
    )
    assert rc == 0, out
    argv = _plan_args(tid)
    at = argv.index("--parts-json") + 1
    without = {key: value for key, value in plain_parts().items() if key != "try"}
    argv[at] = json.dumps(without)

    rc, out = _run(repo, capsys, "--as", "dev", *argv)

    assert rc != 0
    assert "plan needs try-it checks or try_skip, not neither" in out["message"]
    assert _run(repo, capsys, "task", "show", "--id", tid)[1]["state"] == "planning"

    checks = [
        {"do": "Export with no rows.", "expect": "A file with the header only.", "input": "wrong"},
        {"do": "Export two rows.", "expect": "Two lines\nunder the header.", "input": "normal"},
    ]
    argv[at] = json.dumps({**without, "try": checks})
    rc, out = _run(repo, capsys, "--as", "dev", *argv)

    assert rc == 0, out
    shown = _run(repo, capsys, "task", "show", "--id", tid)[1]
    assert shown["state"] == "plan_review"
    assert shown["plans"][-1]["parts"]["try"] == checks
    plan = Path(out["artifact_path"]).read_text(encoding="utf-8")
    assert (
        "## How a user will try it\n"
        "1. Do: Export with no rows. _(wrong or edge input)_\n"
        "   Expect: A file with the header only.\n"
        "2. Do: Export two rows.\n"
        "   Expect: Two lines under the header.\n"
    ) in plan
