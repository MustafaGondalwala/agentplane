"""A git worktree resolves to the main checkout's project (ADR-0003, K14)."""

from __future__ import annotations

import io
import json
import os
import shlex
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import ProjectRequiredError
from agentplane.cli.main import main
from agentplane.cli.project import add_project, resolve_project


def _git(cwd: Path, *args: str) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    git = shutil.which("git")
    assert git is not None
    command = [git, *identity, *args]
    subprocess.run(command, cwd=cwd, env=env, check=True, capture_output=True)  # noqa: S603


def _repo(tmp_path: Path, *, tracked_state: bool) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    if tracked_state:
        (repo / ".agentplane").mkdir()
        (repo / ".agentplane" / "modules.toml").write_text("", encoding="utf-8")
        _git(repo, "add", ".agentplane")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    return repo


@pytest.mark.parametrize("location", ["repo/.worktrees/one", "outside"])
def test_a_worktree_resolves_to_the_registered_main_checkout(tmp_path: Path, location: str) -> None:
    repo = _repo(tmp_path, tracked_state=True)
    cfg = tmp_path / "config.toml"
    add_project(repo, project_id="demo", config_path=cfg)
    tree = tmp_path / location
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    (tree / "src").mkdir()

    for cwd in (tree, tree / "src"):
        resolved = resolve_project(env={}, cwd=cwd, config_path=cfg)
        assert (resolved.id, resolved.state_dir) == ("demo", (repo / ".agentplane").resolve())


def test_a_registered_worktree_keeps_its_own_project(tmp_path: Path) -> None:
    repo = _repo(tmp_path, tracked_state=True)
    cfg = tmp_path / "config.toml"
    add_project(repo, project_id="demo", config_path=cfg)
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    add_project(tree, project_id="tree", config_path=cfg)

    assert resolve_project(env={}, cwd=tree, config_path=cfg).id == "tree"


def test_a_main_checkout_without_state_leaves_the_worktrees_own(tmp_path: Path) -> None:
    repo = _repo(tmp_path, tracked_state=False)
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    (tree / ".agentplane").mkdir()
    cfg = tmp_path / "config.toml"

    resolved = resolve_project(env={}, cwd=tree, config_path=cfg)
    assert resolved.state_dir == (tree / ".agentplane").resolve()


def test_a_copied_git_file_does_not_reach_another_checkouts_board(tmp_path: Path) -> None:
    repo = _repo(tmp_path, tracked_state=True)
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    copy = tmp_path / "copy"
    copy.mkdir()
    shutil.copy(tree / ".git", copy / ".git")

    with pytest.raises(ProjectRequiredError):
        resolve_project(env={}, cwd=copy, config_path=tmp_path / "config.toml")


# A trial run must not reach a board in use (T-78). The fault: a temporary HOME moves only the
# user config, so the walk-up from a work folder still found the real board.


@pytest.fixture(autouse=True)
def _no_daemon_from_init(monkeypatch: pytest.MonkeyPatch) -> None:
    """``init`` must not bind a port, install a login item or run its other offers."""
    started = {"ok": True, "already": False, "pid": None, "detail": "skipped", "next": None}
    skipped = {"ok": True, "skipped": True}
    monkeypatch.setattr("agentplane.cli.main.start_detached", lambda **_kwargs: started)
    monkeypatch.setattr("agentplane.cli.main.port_blocked", lambda _port, _config: None)
    monkeypatch.setattr("agentplane.cli.main.install_autostart", lambda **_kwargs: skipped)
    monkeypatch.setattr("agentplane.cli.main.init_offers.run_offers", lambda *_a, **_k: {})


def _run(
    cwd: Path,
    home: Path,
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[int, dict[str, Any]]:
    """One command as a chat with this HOME would run it; returns the JSON answer."""
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    capsys.readouterr()
    rc = main(["--json", *argv], env={}, cwd=cwd)
    captured = capsys.readouterr()
    text = captured.out if rc == 0 else captured.err
    return rc, json.loads(text.strip().splitlines()[-1])


def _init(
    repo: Path, home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    argv = ["init", str(repo), "--yes", "--no-scan", "--no-autostart"]
    rc, answer = _run(repo, home, argv, capsys, monkeypatch)
    assert rc == 0, answer


def _dump(state_dir: Path) -> str:
    """Everything the board holds, as SQL."""
    conn = sqlite3.connect(state_dir / "plane.db")
    try:
        return "\n".join(conn.iterdump())
    finally:
        conn.close()


def _activity(state_dir: Path) -> dict[str, bytes]:
    """The activity lines hooks record, which are files beside the database."""
    return {path.name: path.read_bytes() for path in (state_dir / "activity").glob("*")}


@pytest.fixture
def board(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A repository set up by its owner with ``init``, and one work folder inside it."""
    repo = _repo(tmp_path, tracked_state=True)
    _init(repo, tmp_path / "owner", capsys, monkeypatch)
    _git(repo, "worktree", "add", "-q", "--detach", str(repo / ".worktrees" / "one"))
    (repo / "src").mkdir()
    return repo


@pytest.mark.parametrize("place", [".", "src", ".worktrees/one"])
@pytest.mark.parametrize(
    "argv", [["whoami"], ["agent", "register", "--id", "ghost", "--role", "coding"]]
)
def test_a_trial_home_cannot_reach_a_board_in_use(
    board: Path,
    tmp_path: Path,
    place: str,
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = _dump(board / ".agentplane")

    rc, answer = _run(board / place, tmp_path / "trial", argv, capsys, monkeypatch)

    assert (rc, answer["ok"], answer["project"]) == (66, False, None)
    assert answer["error"]["code"] == "project_required"
    assert "does not list the board" in answer["error"]["message"]
    assert _dump(board / ".agentplane") == before


def _config(home: Path) -> Path:
    return home / ".config" / "agentplane" / "config.toml"


def _register(agent_id: str) -> list[str]:
    return ["agent", "register", "--id", agent_id, "--role", "coding"]


def test_a_worker_in_a_work_folder_keeps_the_owners_board(
    board: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = tmp_path / "owner"
    tree = board / ".worktrees" / "one"

    rc, answer = _run(tree, owner, _register("worker"), capsys, monkeypatch)

    assert rc == 0, answer
    assert answer["project"]["source"] == f"cwd {board.resolve()}"
    assert "worker" in _dump(board / ".agentplane")


def test_a_scratch_project_with_its_own_trial_home_works(
    board: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trial = tmp_path / "trial"
    scratch = tmp_path / "scratch"
    (scratch / "src").mkdir(parents=True)
    _init(scratch, trial, capsys, monkeypatch)
    before = _dump(board / ".agentplane")

    rc, answer = _run(scratch / "src", trial, _register("ghost"), capsys, monkeypatch)

    assert rc == 0, answer
    assert "ghost" in _dump(scratch / ".agentplane")
    assert _dump(board / ".agentplane") == before


def test_a_project_the_caller_names_is_never_refused(board: Path, tmp_path: Path) -> None:
    trial = _config(tmp_path / "trial")
    owner = _config(tmp_path / "owner")
    state = (board / ".agentplane").resolve()

    by_path = resolve_project(project_arg=str(board), env={}, cwd=tmp_path, config_path=trial)
    by_id = resolve_project(project_arg="repo", env={}, cwd=tmp_path, config_path=owner)
    by_env = resolve_project(env={"AGENT_PLANE_DIR": str(state)}, cwd=tmp_path, config_path=trial)

    assert {by_path.state_dir, by_id.state_dir, by_env.state_dir} == {state}


def test_the_config_flag_decides_which_boards_are_listed(
    board: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    listing = ["--config", str(_config(tmp_path / "owner")), "whoami"]
    other = ["--config", str(tmp_path / "other.toml"), "whoami"]

    rc_listing, answer = _run(board, tmp_path / "trial", listing, capsys, monkeypatch)
    rc_other, refused = _run(board, tmp_path / "owner", other, capsys, monkeypatch)

    assert rc_listing == 0, answer
    assert rc_other == 66, refused
    assert str(tmp_path / "other.toml") in refused["error"]["message"]


def test_a_hook_writes_for_the_owner_and_not_for_a_trial(
    board: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = tmp_path / "owner"
    tree = board / ".worktrees" / "one"
    _run(tree, owner, _register("worker"), capsys, monkeypatch)
    bind = ["bind", "--agent", "worker", "--session", "s1", "--runtime", "claude"]
    _run(tree, owner, bind, capsys, monkeypatch)
    hook = ["hook", "claude", "UserPromptSubmit"]
    state = board / ".agentplane"
    before = (_dump(state), _activity(state))

    monkeypatch.setattr("sys.stdin", io.StringIO('{"session_id": "s1"}'))
    rc_trial, _ = _run(tree, tmp_path / "trial", hook, capsys, monkeypatch)
    assert (rc_trial, _dump(state), _activity(state)) == (66, *before)

    monkeypatch.setattr("sys.stdin", io.StringIO('{"session_id": "s1"}'))
    rc_owner, answer = _run(tree, owner, hook, capsys, monkeypatch)
    assert rc_owner == 0, answer
    assert _activity(state) != before[1]


def test_a_trial_can_read_a_skill_and_nothing_is_counted(
    board: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _dump(board / ".agentplane")
    show = ["skill", "show", "start-task"]

    rc, answer = _run(board, tmp_path / "trial", show, capsys, monkeypatch)

    assert rc == 0, answer
    assert _dump(board / ".agentplane") == before


def test_a_fresh_clone_works_before_and_after_init(
    board: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _git(board, "add", ".agentplane")
    _git(board, "commit", "-q", "-m", "state")
    _git(tmp_path, "clone", "-q", str(board), str(tmp_path / "clone"))
    clone = tmp_path / "clone"
    newcomer = tmp_path / "newcomer"
    assert not (clone / ".agentplane" / "plane.db").exists()

    for argv in (["whoami"], _register("first"), ["agent", "list"]):
        rc, answer = _run(clone, newcomer, argv, capsys, monkeypatch)
        assert rc == 0, (argv, answer)

    _init(clone, newcomer, capsys, monkeypatch)
    rc, answer = _run(clone, newcomer, ["agent", "list"], capsys, monkeypatch)

    assert rc == 0, answer
    assert [row["agent_id"] for row in answer["result"]] == ["first"]


@pytest.mark.parametrize("as_json", [True, False])
def test_the_next_line_never_offers_init(
    board: Path,
    tmp_path: Path,
    as_json: bool,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "trial"))
    capsys.readouterr()

    assert main([*(["--json"] if as_json else []), "whoami"], env={}, cwd=board) == 66

    err = capsys.readouterr().err
    message = json.loads(err)["error"]["message"] if as_json else err
    next_line = message.split("next: ")[1].strip()
    assert next_line == f"work in a folder outside {board.resolve()}"
    assert "agentplane init" not in next_line
    if as_json:
        assert json.loads(err)["error"]["details"]["next"] == next_line


def test_the_owners_command_in_the_message_lists_the_board_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "my repo"  # a space: the printed command has to be quoted
    repo.mkdir()
    owner = tmp_path / "owner"
    _init(repo, owner, capsys, monkeypatch)
    _run(repo, owner, ["project", "remove", "my-repo"], capsys, monkeypatch)
    rc, refused = _run(repo, owner, ["whoami"], capsys, monkeypatch)
    assert rc == 66, refused

    message = refused["error"]["message"]
    command = shlex.split(message.split("not for an agent: ")[1].split(" lists it again")[0])
    assert command[0] == "agentplane"
    # The person types the command at a terminal and answers yes to what init asks.
    terminal = io.StringIO()
    monkeypatch.setattr(terminal, "isatty", lambda: True)
    monkeypatch.setattr("sys.stdin", terminal)
    monkeypatch.setattr("agentplane.cli.main._answer", lambda _prompt: "y")
    rc_init, answer = _run(tmp_path, owner, command[1:], capsys, monkeypatch)
    rc, again = _run(repo, owner, ["whoami"], capsys, monkeypatch)

    assert (rc_init, rc) == (0, 0), (answer, again)


@pytest.mark.parametrize("content", [b"not a database at all, only some bytes" * 8, b""])
def test_a_board_file_that_is_broken_is_left_alone_and_an_empty_one_is_new(
    tmp_path: Path,
    content: bytes,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    database = repo / ".agentplane" / "plane.db"
    database.parent.mkdir(parents=True)
    database.write_bytes(content)

    rc, answer = _run(repo, tmp_path / "trial", ["whoami"], capsys, monkeypatch)

    assert rc == (66 if content else 0), answer
    assert database.read_bytes() == content


def test_an_older_board_is_refused_and_not_upgraded(
    board: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = sqlite3.connect(board / ".agentplane" / "plane.db")
    conn.execute("PRAGMA user_version = 9")
    conn.close()
    before = _dump(board / ".agentplane")

    rc, answer = _run(board, tmp_path / "trial", ["upgrade"], capsys, monkeypatch)

    assert rc == 66, answer
    assert _dump(board / ".agentplane") == before


def test_a_board_init_never_set_up_works_as_before(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)

    for argv in (_register("one"), _register("two"), ["agent", "list"]):
        rc, answer = _run(repo, tmp_path / "home", argv, capsys, monkeypatch)
        assert rc == 0, (argv, answer)


def test_a_board_listed_through_a_link_is_recognised(
    board: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    link = tmp_path / "link"
    link.symlink_to(board, target_is_directory=True)
    cfg = tmp_path / "linked.toml"
    cfg.write_text(f'[projects.linked]\nrepo_path = "{link}"\n', encoding="utf-8")

    assert resolve_project(env={}, cwd=board / "src", config_path=cfg).id == "linked"


def test_a_board_listed_in_another_case_is_recognised(board: Path, tmp_path: Path) -> None:
    other_case = board.parent / board.name.upper()
    if not other_case.exists():
        pytest.skip("this file system tells upper case from lower case")
    cfg = tmp_path / "cased.toml"
    cfg.write_text(f'[projects.cased]\nrepo_path = "{other_case}"\n', encoding="utf-8")

    resolved = resolve_project(env={}, cwd=board, config_path=cfg)

    assert resolved.state_dir.samefile(board / ".agentplane")
