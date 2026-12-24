"""Tokens per agent from local transcripts: off by default, bounded, numbers only."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.routes import ApiRouter
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.scheduler import loop
from agentplane.services import roles, usage
from agentplane.storage.db import database_file, write_connection
from agentplane.storage.repositories import agents, sessions, settings

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
PROMPT = "the secret prompt text"


def _clock() -> datetime:
    return NOW


def _project(tmp_path: Path, *, enabled: bool = True) -> tuple[Path, Path]:
    repo, home = tmp_path / "demo", tmp_path / "home"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        for agent_id in ("w1", "cursor-1"):
            agents.upsert_agent(
                conn,
                agent_id=agent_id,
                role="coding",
                tier="worker",
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=NOW.isoformat(),
            )
        sessions.bind_session(conn, "chat-1", "w1", runtime="claude", now=NOW.isoformat())
        if enabled:
            settings.set_setting(conn, usage.SETTING, "true", now=NOW.isoformat())
    return repo, home


def _line(message_id: str, output: int, *, at: datetime = NOW) -> str:
    message = {
        "id": message_id,
        "model": "model-a",
        "content": PROMPT,
        "usage": {
            "input_tokens": 10,
            "cache_creation_input_tokens": 20,
            "cache_read_input_tokens": 30,
            "output_tokens": output,
        },
    }
    return json.dumps({"timestamp": at.isoformat(), "cwd": "/x", "message": message}) + "\n"


def _transcript(home: Path, session_id: str, text: str, *, sub: str = "") -> Path:
    folder = home / ".claude" / "projects" / "slug"
    path = folder / session_id / "subagents" / sub if sub else folder / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _rows(repo: Path) -> list[dict[str, Any]]:
    result = usage.report(repo / ".agentplane", clock=_clock)
    return list(result["rows"])


def _collect(repo: Path, home: Path, **options: Any) -> int:
    return usage.collect(repo / ".agentplane", clock=_clock, home=home, **options)


def test_off_by_default_opens_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, home = _project(tmp_path, enabled=False)
    _transcript(home, "chat-1", _line("m1", 5))

    def refuse(*_args: object) -> None:
        raise AssertionError("a transcript was looked for")

    monkeypatch.setattr(usage, "_transcripts", refuse)
    assert _collect(repo, home) == 0
    assert usage.report(repo / ".agentplane", clock=_clock)["enabled"] is False


def test_bound_chats_and_their_subagents_count_each_answer_once(tmp_path: Path) -> None:
    repo, home = _project(tmp_path)
    _transcript(
        home, "chat-1", _line("m1", 1) + _line("m1", 7) + "not json\n[1]\n" + _line("m2", 2)
    )
    _transcript(home, "chat-1", _line("m3", 4), sub="agent-a.jsonl")
    _transcript(home, "someone-else", _line("m4", 100))

    _collect(repo, home)

    (row,) = _rows(repo)
    assert (row["agent_id"], row["client"], row["model"], row["day"]) == (
        "w1",
        "claude",
        "model-a",
        "2026-12-13",
    )
    assert (row["answers"], row["input"], row["cache_read"], row["output"]) == (3, 30, 90, 13)
    assert usage.report(repo / ".agentplane", clock=_clock)["not_measured"] == ["cursor-1"]


def test_nothing_but_numbers_and_names_is_stored(tmp_path: Path) -> None:
    repo, home = _project(tmp_path)
    _transcript(home, "chat-1", _line("m1", 5))
    _collect(repo, home)

    database = database_file(repo / ".agentplane")
    stored = database.read_bytes()
    wal = database.with_name(database.name + "-wal")
    stored += wal.read_bytes() if wal.is_file() else b""
    assert b"m1" in stored
    assert PROMPT.encode() not in stored and b"slug" not in stored


def test_a_large_file_is_read_in_pieces_and_resumes(tmp_path: Path) -> None:
    repo, home = _project(tmp_path)
    lines = [_line(f"m{n}", 1) for n in range(20)]
    path = _transcript(home, "chat-1", "".join(lines) + _line("half", 9).rstrip("\n"))

    first = _collect(repo, home, budget=len(lines[0]) * 5)
    assert 0 < first < 20
    while _collect(repo, home, budget=len(lines[0]) * 5):
        pass
    assert _rows(repo)[0]["answers"] == 20

    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n")
    _collect(repo, home)
    assert _rows(repo)[0]["answers"] == 21

    path.write_text(_line("again", 1), encoding="utf-8")  # replaced by a shorter file
    _collect(repo, home)
    assert _rows(repo)[0]["answers"] == 22


def test_a_line_too_long_to_hold_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, home = _project(tmp_path)
    monkeypatch.setattr(usage, "_MAX_LINE", 400)
    _transcript(home, "chat-1", "x" * 1500 + "\n" + _line("m1", 5))
    _collect(repo, home)
    assert _rows(repo)[0]["answers"] == 1


def test_an_odd_session_id_and_a_link_out_of_the_folder_are_refused(tmp_path: Path) -> None:
    repo, home = _project(tmp_path)
    with write_connection(repo / ".agentplane") as conn:
        sessions.bind_session(conn, "../*", "w1", runtime="cli", now=NOW.isoformat())
    outside = tmp_path / "outside.jsonl"
    outside.write_text(_line("m9", 5), encoding="utf-8")
    link = home / ".claude" / "projects" / "slug" / "chat-1.jsonl"
    link.parent.mkdir(parents=True)
    link.symlink_to(outside)

    assert _collect(repo, home) == 0


def test_old_rows_are_deleted(tmp_path: Path) -> None:
    repo, home = _project(tmp_path)
    _transcript(home, "chat-1", _line("old", 5, at=NOW - timedelta(days=91)) + _line("new", 5))
    _collect(repo, home)
    assert usage.report(repo / ".agentplane", days=1000, clock=_clock)["rows"][0]["answers"] == 1

    # Switched off, what is stored still ages out.
    with write_connection(repo / ".agentplane") as conn:
        settings.set_setting(conn, usage.SETTING, "false", now=NOW.isoformat())
    usage.collect(repo / ".agentplane", clock=lambda: NOW + timedelta(days=91), home=home)
    assert usage.report(repo / ".agentplane", days=1000, clock=_clock)["rows"] == []


def test_an_agent_cannot_turn_it_on(tmp_path: Path) -> None:
    repo, _ = _project(tmp_path, enabled=False)
    with write_connection(repo / ".agentplane") as conn, pytest.raises(PermissionError):
        roles.change_setting(conn, usage.SETTING, "true", human_via=None, now=NOW.isoformat())


def test_the_cli_the_route_and_the_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, home = _project(tmp_path)
    _transcript(home, "chat-1", _line("m1", 5))
    monkeypatch.setenv("HOME", str(home))
    config = tmp_path / "c.toml"
    add_project(repo, project_id="demo", config_path=config)

    loop.DaemonScheduler(config_path=config, clock=_clock).tick_once()

    router = ApiRouter(config_path=config, clock=_clock)
    body = router.handle("GET", "/v1/projects/demo/usage", auth="bearer").body
    assert body["usage"]["rows"][0]["output"] == 5
    argv = ["--json", "--config", str(config), "usage", "--days", "2"]
    assert main(argv, env={}, cwd=repo, clock=_clock) == 0
    shown = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["result"]
    assert shown["rows"][0]["answers"] == 1
    assert usage.report(tmp_path / "nothing", clock=_clock)["rows"] == []
    assert usage.collect(tmp_path / "nothing") == 0


def _raw(**over: Any) -> str:
    data = json.loads(_line("ok", 5))
    data["timestamp"] = over.pop("timestamp", data["timestamp"])
    data["message"].update(over)
    return json.dumps(data) + "\n"


@pytest.mark.parametrize(
    "line",
    [
        _raw(timestamp="0001-01-01T00:00:00+14:00"),
        _raw(timestamp="9999-12-31T23:59:59-14:00"),
        _raw(timestamp=5),
        _raw(id="\ud800"),
        _raw(id=None),
        _raw(usage=[1]),
        _raw(usage={"input_tokens": 2**80}),
    ],
)
def test_no_line_stops_the_counting(tmp_path: Path, line: str) -> None:
    repo, home = _project(tmp_path)
    _transcript(home, "chat-1", line + _line("after", 3))
    _collect(repo, home)
    assert sum(row["answers"] for row in _rows(repo)) >= 1
    assert _collect(repo, home) == 0  # the position moved past the bad line


def test_no_transcript_text_is_stored_through_the_model_id_or_file_name(tmp_path: Path) -> None:
    repo, home = _project(tmp_path)
    sentence = "the launch code is swordfish"
    _transcript(home, "chat-1", _raw(model=sentence) + _raw(id=sentence) + _raw(model="\ud800"))
    _transcript(home, "chat-1", _line("sub", 1), sub="swordfish-notes.jsonl")

    _collect(repo, home)

    database = database_file(repo / ".agentplane")
    stored = database.read_bytes()
    wal = database.with_name(database.name + "-wal")
    stored += wal.read_bytes() if wal.is_file() else b""
    assert b"swordfish" not in stored
    assert {row["model"] for row in _rows(repo)} == {"unknown", "model-a"}


def test_an_unreadable_file_and_a_failing_count_do_not_end_the_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, home = _project(tmp_path)
    blocked = _transcript(home, "chat-1", _line("m1", 5))
    _transcript(home, "chat-1", _line("m2", 5), sub="agent-a.jsonl")
    blocked.chmod(0)
    try:
        _collect(repo, home)
    finally:
        blocked.chmod(0o600)
    assert _rows(repo)[0]["answers"] >= 1

    def fail(*_args: object, **_kwargs: object) -> int:
        raise OverflowError("anything")

    config = tmp_path / "c.toml"
    add_project(repo, project_id="demo", config_path=config)
    monkeypatch.setattr(usage, "collect", fail)
    summary = loop.DaemonScheduler(config_path=config, clock=_clock).tick_once()
    assert "error" not in summary["projects"]["demo"]


def _antigravity(home: Path, session_id: str, *lines: dict[str, Any]) -> None:
    folder = home / ".gemini" / "antigravity" / "brain" / session_id / ".system_generated" / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(line) + "\n" for line in lines)
    (folder / "transcript.jsonl").write_text(text, encoding="utf-8")


def _step(index: object, output: int = 5, **more: Any) -> dict[str, Any]:
    return {
        "step_index": index,
        "created_at": "2026-12-13T12:00:00Z",
        "model": "model-g",
        "content": PROMPT,
        "thinking": PROMPT,
        "input_tokens": 10,
        "cache_read_tokens": 30,
        "output_tokens": output,
        **more,
    }


def _bind(repo: Path, agent_id: str, session_id: str, runtime: str, *, on: bool = False) -> None:
    with write_connection(repo / ".agentplane") as conn:
        sessions.bind_session(conn, session_id, agent_id, runtime=runtime, now=NOW.isoformat())
        if on:
            settings.set_setting(conn, usage.ANTIGRAVITY_SETTING, "true", now=NOW.isoformat())


def test_antigravity_is_not_read_until_its_own_setting_is_on(tmp_path: Path) -> None:
    repo, home = _project(tmp_path)  # the Claude Code setting is on
    _bind(repo, "cursor-1", "ag-1", "antigravity")
    _antigravity(home, "ag-1", _step(1))
    assert usage.collect(repo / ".agentplane", clock=_clock, home=home) == 0
    report = usage.report(repo / ".agentplane", clock=_clock)
    assert report["rows"] == []
    assert report["not_measured_reasons"]["cursor-1"] == "usage.read_antigravity is off"


def test_antigravity_counts_without_text_and_without_cache_write(tmp_path: Path) -> None:
    repo, home = _project(tmp_path, enabled=False)
    _bind(repo, "w1", "ag-1", "antigravity", on=True)
    _antigravity(
        home,
        "ag-1",
        _step(1),
        _step(1, output=9),
        _step(2, model=None),
        _step("x"),
        {"step_index": 3, "created_at": "2026-12-13T12:00:00Z", "content": PROMPT},
    )
    _antigravity(home, "ag-unbound", _step(1, output=1000))
    _transcript(home, "chat-1", _line("m1", 500))  # Claude Code is off
    usage.collect(repo / ".agentplane", clock=_clock, home=home)
    usage.collect(repo / ".agentplane", clock=_clock, home=home)
    rows = _rows(repo)
    assert [(r["client"], r["model"], r["answers"], r["output"]) for r in rows] == [
        ("antigravity", "model-g", 1, 9),
        ("antigravity", "unknown", 1, 5),
    ]
    assert rows[0]["cache_write"] is None and rows[0]["cache_read"] == 30
    stored = database_file(repo / ".agentplane").read_bytes()
    assert PROMPT.encode() not in stored


def test_an_antigravity_task_shows_no_cache_write(tmp_path: Path) -> None:
    repo, home = _project(tmp_path, enabled=False)
    _bind(repo, "w1", "ag-1", "antigravity", on=True)
    with write_connection(repo / ".agentplane") as conn:
        conn.execute(
            "INSERT INTO events (ts, channel, from_agent, to_agent, task_id, kind, summary, "
            "payload_json) VALUES (?, 'task', 'human', 'w1', 't1', 'task.assigned', '', ?)",
            ((NOW - timedelta(hours=1)).isoformat(), '{"assignee": "w1", "state": "planning"}'),
        )
    _antigravity(home, "ag-1", _step(1))
    usage.collect(repo / ".agentplane", clock=_clock, home=home)
    total = usage.for_task(repo / ".agentplane", "t1", clock=_clock)
    assert (total["output"], total["cache_write"], total["partial"]) == (5, None, True)


def test_a_linked_antigravity_file_outside_its_folder_is_not_read(tmp_path: Path) -> None:
    repo, home = _project(tmp_path, enabled=False)
    _bind(repo, "w1", "ag-1", "antigravity", on=True)
    brain = home / ".gemini" / "antigravity" / "brain"
    logs = brain / "ag-1" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    outside = tmp_path / "outside.jsonl"
    outside.write_text(json.dumps(_step(1)) + "\n", encoding="utf-8")
    (logs / "transcript.jsonl").symlink_to(outside)
    assert usage.collect(repo / ".agentplane", clock=_clock, home=home) == 0


def test_each_unmeasured_agent_has_a_reason(tmp_path: Path) -> None:
    repo, _ = _project(tmp_path, enabled=False)
    report = usage.report(repo / ".agentplane", clock=_clock)
    assert report["not_measured_reasons"] == {
        "cursor-1": "no chat is bound to this agent",
        "w1": "usage.read_transcripts is off",
    }
    _bind(repo, "cursor-1", "cur-1", "cursor")
    reasons = usage.report(repo / ".agentplane", clock=_clock)["not_measured_reasons"]
    assert reasons["cursor-1"].startswith("Cursor keeps no token counts")


def test_an_agent_cannot_turn_antigravity_reading_on(tmp_path: Path) -> None:
    repo, _ = _project(tmp_path, enabled=False)
    with write_connection(repo / ".agentplane") as conn, pytest.raises(PermissionError):
        roles.change_setting(
            conn, usage.ANTIGRAVITY_SETTING, "true", human_via=None, now=NOW.isoformat()
        )


@pytest.mark.parametrize("runtime", ["cursor", "antigravity"])
def test_an_unbound_chat_is_told_how_to_bind(
    tmp_path: Path,
    runtime: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _ = _project(tmp_path)
    event = "sessionStart" if runtime == "cursor" else "SessionStart"

    def start(session_id: str) -> str:
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"conversationId": session_id})))
        argv = ["hook", runtime, event]
        assert main(argv, env={}, cwd=repo) == 0
        return str(json.loads(capsys.readouterr().out).get("additional_context", ""))

    assert f"--session new-1 --runtime {runtime}" in start("new-1")
    assert "not bound" not in start("chat-1")
    assert start("bad id; rm -rf") == ""


@pytest.mark.parametrize(
    "counts", [{"usage": {"inputTokens": 500}}, {"input_tokens": "500", "output_tokens": None}]
)
def test_a_chat_whose_file_holds_no_count_stays_not_measured(
    tmp_path: Path, counts: dict[str, Any]
) -> None:
    repo, home = _project(tmp_path, enabled=False)
    _bind(repo, "w1", "ag-1", "antigravity", on=True)
    line = {"step_index": 1, "created_at": "2026-12-13T12:00:00Z", **counts}
    _antigravity(home, "ag-1", line)
    usage.collect(repo / ".agentplane", clock=_clock, home=home)
    report = usage.report(repo / ".agentplane", clock=_clock)
    assert report["rows"] == [] and "w1" in report["not_measured"]
    assert report["not_measured_reasons"]["w1"] == "no token count has been found for its chat"


def test_a_binding_that_names_no_app_is_not_taken_for_claude_code(tmp_path: Path) -> None:
    repo, _ = _project(tmp_path, enabled=False)
    _bind(repo, "cursor-1", "x-1", "cli", on=True)
    reason = usage.report(repo / ".agentplane", clock=_clock)["not_measured_reasons"]["cursor-1"]
    assert reason.endswith("its binding names no app, and off: usage.read_transcripts")
