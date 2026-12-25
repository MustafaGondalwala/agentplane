"""``agentplane ticket`` lifecycle verbs and who may run them."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.task_text import FOR_YOU

from agentplane.cli.main import main


@pytest.fixture
def run(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> Any:
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    cfg = str(tmp_path / "config.toml")

    def _run(actor: str, *argv: str) -> tuple[int, Any]:
        identity = ["--as", actor] if actor else []
        rc = main(["--json", "--config", cfg, *identity, *argv], env={}, cwd=repo)
        captured = capsys.readouterr()
        body = json.loads((captured.out if rc == 0 else captured.err).strip().splitlines()[-1])
        return rc, body["result"] if rc == 0 else body["error"]

    # Only the human may grant rights: these run as at an interactive terminal.
    with monkeypatch.context() as patch:
        patch.setattr(sys.stdin, "isatty", lambda: True)
        for key, value in (("qa_agent", "qa"), ("master_address", "master")):
            assert _run("", "settings", "set", key, value)[0] == 0
        assert _run("", "agent", "register", "--id", "master", "--tier", "master")[0] == 0
    return _run


def _ok(run: Any, actor: str, *argv: str) -> Any:
    rc, out = run(actor, "ticket", *argv)
    assert rc == 0, out
    return out


def test_concern_to_closed_ticket(run: Any) -> None:
    concern = _ok(run, "dev", "raise-concern", "--title", "Broken thing")
    assert [c["concern_id"] for c in _ok(run, "", "concerns")] == [concern["concern_id"]]
    accepted = _ok(
        run,
        "qa",
        "accept-concern",
        "--id",
        concern["concern_id"],
        "--severity",
        "major",
        "--evidence",
        "src/a.py:1",
    )
    tid = accepted["ticket"]["ticket_id"]
    _ok(run, "master", "triage", "--id", tid, "--root-cause", "typo", "--acceptance", "works")
    _ok(run, "master", "assign", "--id", tid, "--owner", "dev")
    _ok(run, "dev", "eta", "--id", tid, "--eta", "20")
    assert _ok(run, "dev", "start", "--id", tid, "--eta", "10")["state"] == "fixing"
    report = json.dumps({"candidates": [], "none_reason": "nothing new"})
    _ok(run, "dev", "fixed", "--id", tid, "--note", "done", "--knowledge-json", report)
    assert _ok(run, "qa", "verify", "--id", tid, "--failed", "--note", "no")["state"] == "assigned"
    _ok(run, "dev", "fixed", "--id", tid, "--note", "again", "--knowledge-json", report)
    _ok(run, "qa", "verify", "--id", tid, "--passed", "--note", "yes")
    assert _ok(run, "master", "close", "--id", tid)["state"] == "closed"
    assert _ok(run, "", "concerns", "--status", "all")[0]["status"] == "accepted"


def test_report_reject_duplicate_decline_and_promote(run: Any) -> None:
    first, second, third = (
        _ok(run, "qa", "report", "--title", title, "--severity", "blocker", "--evidence", "log")[
            "ticket_id"
        ]
        for title in ("one", "two", "three")
    )
    assert _ok(run, "qa", "reject", "--id", first, "--reason", "not a bug")["state"] == "rejected"
    dup = _ok(run, "qa", "duplicate", "--id", second, "--of", third)
    assert dup["state"] == "duplicate"

    rc, err = run("dev", "ticket", "promote", "--id", third)
    assert rc == 1
    assert "only a master" in err["message"]
    rc, tasks = run("", "task", "list")
    assert tasks == []
    promoted = _ok(run, "master", "promote", "--id", third, "--for-you", FOR_YOU)
    assert promoted["ticket"]["task_id"] == promoted["task"]["task_id"]
    assert promoted["task"]["priority"] == 0

    concern = _ok(run, "dev", "raise-concern", "--title", "Nit")
    declined = _ok(
        run, "qa", "decline-concern", "--id", concern["concern_id"], "--reason", "by design"
    )
    assert declined["status"] == "declined"


@pytest.mark.parametrize(
    ("state", "message"),
    [
        ("promoted", "already promoted"),
        ("rejected", "is rejected"),
        ("duplicate", "is duplicate"),
        ("closed", "is closed"),
    ],
)
def test_promote_refusal_creates_no_task(run: Any, state: str, message: str) -> None:
    tid, other = (
        _ok(run, "qa", "report", "--title", title, "--severity", "minor", "--evidence", "log")[
            "ticket_id"
        ]
        for title in ("one", "two")
    )
    if state == "promoted":
        _ok(run, "master", "promote", "--id", tid, "--for-you", FOR_YOU)
    elif state == "rejected":
        _ok(run, "qa", "reject", "--id", tid, "--reason", "no")
    elif state == "duplicate":
        _ok(run, "qa", "duplicate", "--id", tid, "--of", other)
    else:
        _ok(run, "master", "triage", "--id", tid, "--root-cause", "r", "--acceptance", "a")
        _ok(run, "master", "assign", "--id", tid, "--owner", "dev")
        _ok(run, "dev", "start", "--id", tid, "--eta", "5")
        report = json.dumps({"candidates": [], "none_reason": "nothing new"})
        _ok(run, "dev", "fixed", "--id", tid, "--note", "done", "--knowledge-json", report)
        _ok(run, "qa", "verify", "--id", tid, "--passed", "--note", "yes")
        _ok(run, "master", "close", "--id", tid)
    before = run("", "task", "list")[1]
    linked = _ok(run, "", "show", "--id", tid)["task_id"]

    rc, err = run("master", "ticket", "promote", "--id", tid, "--for-you", FOR_YOU)

    assert rc == 1
    assert message in err["message"]
    assert run("", "task", "list")[1] == before
    assert _ok(run, "", "show", "--id", tid)["task_id"] == linked


@pytest.mark.parametrize(
    "argv",
    [
        ("report", "--title", "t", "--severity", "minor"),
        ("decline-concern", "--id", "c", "--reason", "r"),
        ("triage", "--id", "t", "--root-cause", "r", "--acceptance", "a"),
        ("assign", "--id", "t", "--owner", "dev"),
        ("close", "--id", "t"),
    ],
)
def test_workers_and_unattended_human_claims_are_refused(
    run: Any, monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...]
) -> None:
    rc, err = run("dev", "ticket", *argv)
    assert rc == 1
    assert "only" in err["message"]
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    rc, err = run("human", "ticket", *argv)
    assert err["code"] == "forbidden"


def test_unassign_and_defer_from_the_cli(run: Any) -> None:
    tid = _ok(
        run, "qa", "report", "--title", "parked", "--severity", "minor", "--evidence", "src/a.py:1"
    )["ticket_id"]
    _ok(run, "master", "triage", "--id", tid, "--root-cause", "rc", "--acceptance", "works")
    _ok(run, "master", "assign", "--id", tid, "--owner", "dev")
    freed = _ok(run, "master", "unassign", "--id", tid, "--note", "owner left")
    assert freed["state"] == "triaged"
    assert freed["owner"] is None
    parked = _ok(run, "master", "defer", "--id", tid, "--reason", "after 1.1")
    assert parked["state"] == "deferred"


def test_promote_needs_for_you_and_the_task_carries_it(run: Any) -> None:
    report = ("report", "--title", "one", "--severity", "minor", "--evidence", "log")
    tid = _ok(run, "qa", *report)["ticket_id"]

    rc, err = run("master", "ticket", "promote", "--id", tid)
    assert rc == 1
    assert "For you" in err["message"]
    assert run("", "task", "list")[1] == []

    promoted = _ok(run, "master", "promote", "--id", tid, "--for-you", FOR_YOU)
    assert promoted["task"]["for_you"] == FOR_YOU
