"""``agentplane join`` suggests a free name and warns when a given name is taken."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplane.cli.join import build_join_prompt, join_payload, suggested_agent_id
from agentplane.cli.listen import listener_pid_path
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo

NOW = datetime(2026, 12, 24, 10, 0, tzinfo=UTC).isoformat()


def _state(tmp_path: Path, registered: tuple[tuple[str, str], ...] = ()) -> Path:
    """A project state folder whose database has ``(agent_id, role)`` agents registered."""
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        for aid, role in registered:
            agents_repo.upsert_agent(
                conn,
                agent_id=aid,
                role=role,
                tier="worker",
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=NOW,
            )
    return state


def _workers(*numbers: int) -> tuple[tuple[str, str], ...]:
    return tuple((f"worker-{n}", "worker") for n in numbers)


def _listen(state: Path, agent_id: str) -> None:
    """Mark ``agent_id`` as listening: its pidfile names this running process."""
    pidfile = listener_pid_path(state, agent_id)
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    pidfile.write_text(str(os.getpid()), encoding="utf-8")


def test_suggests_worker_6_when_worker_1_to_5_are_registered(tmp_path: Path) -> None:
    state = _state(tmp_path, _workers(1, 2, 3, 4, 5))

    payload = join_payload(project_id="demo", role="worker", state_dir=state)

    assert payload["agent_id"] == "worker-6"
    assert payload["warning"] is None


def test_empty_board_suggests_worker_1(tmp_path: Path) -> None:
    state = _state(tmp_path)

    payload = join_payload(project_id="demo", role="worker", state_dir=state)

    assert payload["agent_id"] == "worker-1"
    assert payload["warning"] is None


def test_reuses_the_lowest_free_number(tmp_path: Path) -> None:
    state = _state(tmp_path, _workers(1, 3))

    payload = join_payload(project_id="demo", role="worker", state_dir=state)

    assert payload["agent_id"] == "worker-2"


def test_other_roles_do_not_take_a_worker_name(tmp_path: Path) -> None:
    state = _state(tmp_path, (("coding-1", "coding"), ("worker-x", "worker")))

    payload = join_payload(project_id="demo", role="worker", state_dir=state)

    assert payload["agent_id"] == "worker-1"


def test_no_database_suggests_worker_1_without_warning() -> None:
    payload = join_payload(project_id="demo", role="worker", state_dir=None)

    assert payload["agent_id"] == "worker-1"
    assert payload["warning"] is None


def test_suggested_agent_id_is_pure() -> None:
    assert suggested_agent_id("coding", ["coding-2", "coding-1", "worker-1"]) == "coding-3"
    assert suggested_agent_id("coding", []) == "coding-1"


def test_taken_name_warns_and_is_still_accepted(tmp_path: Path) -> None:
    state = _state(tmp_path, _workers(1))

    payload = join_payload(project_id="demo", role="worker", agent_id="worker-1", state_dir=state)

    assert payload["agent_id"] == "worker-1"
    assert payload["warning"] is not None
    assert "already registered" in payload["warning"]


def test_taken_name_with_a_live_listener_says_so(tmp_path: Path) -> None:
    state = _state(tmp_path, _workers(1))
    _listen(state, "worker-1")

    payload = join_payload(project_id="demo", role="worker", agent_id="worker-1", state_dir=state)

    assert payload["warning"] is not None
    assert "listening chat" in payload["warning"]


def test_new_explicit_name_has_no_warning(tmp_path: Path) -> None:
    state = _state(tmp_path, _workers(1))

    payload = join_payload(project_id="demo", role="worker", agent_id="alice", state_dir=state)

    assert payload["agent_id"] == "alice"
    assert payload["warning"] is None


def test_master_text_no_longer_suggests_a_worker_name() -> None:
    prompt = build_join_prompt(project_id="demo", role="master", agent_id="ap-master")

    assert "--id worker-1" not in prompt
    assert "picks a free name" in prompt


@pytest.mark.parametrize("bad", ["Bad Name", "x/y"])
def test_invalid_explicit_name_is_still_refused(tmp_path: Path, bad: str) -> None:
    state = _state(tmp_path)

    with pytest.raises(ValueError):
        join_payload(project_id="demo", role="worker", agent_id=bad, state_dir=state)


def test_the_join_command_puts_the_warning_on_stderr_and_the_prompt_on_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = _state(tmp_path, _workers(1))
    repo = state.parent
    cfg = tmp_path / "config.toml"
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)

    rc = main(
        ["--config", str(cfg), "join", "--role", "worker", "--id", "worker-1"],
        env={},
        cwd=repo,
    )

    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err.startswith("warning: worker-1 is already registered")
    assert "warning" not in captured.out
    assert "agentplane --as worker-1 agent register" in captured.out
