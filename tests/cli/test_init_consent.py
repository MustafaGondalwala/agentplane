"""``init`` asks once before it writes anything, and says what it did."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import _init_yes_command, main
from agentplane.cli.project import preview_project_id, set_daemon_autostart


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What init started. No daemon and no login item on this machine."""
    seen: list[str] = []

    def daemon(**_kwargs: object) -> dict[str, Any]:
        seen.append("daemon")
        return {"ok": True, "already": False, "pid": None, "detail": "", "next": None}

    monkeypatch.setattr("agentplane.cli.main.start_detached", daemon)
    monkeypatch.setattr("agentplane.cli.main.port_blocked", lambda _port, _config: None)
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart", lambda **_k: {"ok": True, "skipped": True}
    )
    return seen


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "small"
    (root / "app").mkdir(parents=True)
    (root / "app" / "main.py").write_text("def run() -> None:\n    pass\n", encoding="utf-8")
    for command in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", "-C", str(root), *command], check=True)  # noqa: S603, S607
    return root


def _files(root: Path) -> set[str]:
    return {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if ".git" not in path.relative_to(root).parts
    }


def _no(prompt: str) -> str:
    return "n"


def _end_of_input(prompt: str) -> str:
    raise EOFError


@pytest.mark.parametrize(
    ("tty", "answer"),
    [(True, _no), (True, _end_of_input), (False, _no)],
    ids=["n", "eof", "no-tty"],
)
@pytest.mark.parametrize("claude", [True, False], ids=["claude", "no-claude"])
def test_without_a_yes_nothing_is_written_and_nothing_started(
    tty: bool,
    answer: Any,
    claude: bool,
    tmp_path: Path,
    repo: Path,
    started: list[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: claude)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: tty)
    monkeypatch.setattr("builtins.input", answer)
    config = tmp_path / "c.toml"
    before = _files(repo)

    rc = main(["--config", str(config), "init", str(repo)], env={}, cwd=tmp_path)

    err = capsys.readouterr().err
    assert rc == 1
    assert _files(repo) == before
    assert not config.exists()
    assert started == []
    assert "nothing was written and no daemon was started" in err
    assert f"next: agentplane init {repo} --yes --no-autostart" in err
    assert "Traceback" not in err


def test_one_yes_sets_up_everything_and_names_a_tester(
    tmp_path: Path,
    repo: Path,
    started: list[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def answer(prompt: str) -> str:
        asked.append(prompt)
        return "y" if prompt.startswith("Set up") else "n"

    monkeypatch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: True)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", answer)
    # c.toml stands for the user's own config here: the join lines are those of a normal init.
    monkeypatch.setattr("agentplane.cli.main.default_config_path", lambda: tmp_path / "c.toml")

    rc = main(
        ["--json", "--config", str(tmp_path / "c.toml"), "init", str(repo), "--no-autostart"],
        env={},
        cwd=tmp_path,
    )

    captured = capsys.readouterr()
    result = json.loads(captured.out.strip().splitlines()[-1])["result"]
    assert rc == 0
    assert [q for q in asked if q.startswith("Set up")] == [
        "Set up agentplane here: apply these client changes, write modules.toml, "
        "register the project and start the daemon? [y/N] "
    ]
    assert result["modules"]["written"] is True
    assert "app/**" in (repo / ".agentplane" / "modules.toml").read_text(encoding="utf-8")
    assert (repo / ".mcp.json").is_file()
    assert started == ["daemon"]
    assert "agentplane join --role qa" in captured.err


def test_the_suggested_command_keeps_the_login_item_choice(tmp_path: Path) -> None:
    config = tmp_path / "c.toml"

    assert _init_yes_command(config) == "agentplane init --yes --no-autostart"
    set_daemon_autostart(True, config)
    assert _init_yes_command(config) == "agentplane init --yes"


def test_the_previewed_id_is_the_one_init_would_register(tmp_path: Path, repo: Path) -> None:
    config = tmp_path / "c.toml"

    assert preview_project_id(repo, None, config) == "small"
    assert preview_project_id(repo, "other", config) == "other"
    with pytest.raises(ValueError, match="invalid project id"):
        preview_project_id(repo, "no spaces", config)
    assert not config.exists()


@pytest.mark.parametrize(
    ("yes", "force", "answer_text", "expected_replace"),
    [
        (True, False, "", False),
        (False, False, "y", False),
        (False, True, "", True),
    ],
    ids=["yes-alone", "prompt-y", "explicit-autostart"],
)
def test_init_autostart_passes_replace_only_for_explicit_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    yes: bool,
    force: bool,
    answer_text: str,
    expected_replace: bool,
) -> None:
    from agentplane.cli.main import _init_autostart

    seen: list[bool] = []

    def fake_install(*, config_path: Path | None = None, replace: bool = False) -> dict[str, Any]:
        seen.append(replace)
        return {"ok": True, "kind": "launchd", "path": str(tmp_path / "u.plist")}

    monkeypatch.setattr("agentplane.cli.main.install_autostart", fake_install)
    monkeypatch.setattr("agentplane.cli.main._at_terminal", lambda: True)
    monkeypatch.setattr("agentplane.cli.main._answer", lambda _prompt: answer_text)

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    from agentplane.cli.project import default_config_path

    outcome = _init_autostart(config_path=default_config_path(), yes=yes, force=force, skip=False)

    assert outcome["ok"] is True
    assert seen == [expected_replace]


def test_a_trial_config_offers_no_login_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentplane.cli.main import _init_autostart

    seen: list[bool] = []
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart",
        lambda **_kwargs: seen.append(True) or {"ok": True, "skipped": False},
    )
    monkeypatch.setattr("agentplane.cli.main._at_terminal", lambda: True)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    scratch = tmp_path / "scratch.toml"
    outcome = _init_autostart(config_path=scratch, yes=True, force=False, skip=False)
    assert outcome["skipped"] is True
    assert seen == []
    assert "init --autostart" in str(outcome.get("next") or outcome.get("detail") or "")
