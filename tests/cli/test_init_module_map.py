"""`agentplane init` leaves a project whose first chat gets real context."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import main


@pytest.fixture(autouse=True)
def _no_daemon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "agentplane.cli.main.start_detached",
        lambda **_kwargs: {"ok": True, "already": False, "pid": None, "detail": "", "next": None},
    )
    monkeypatch.setattr("agentplane.cli.main.port_blocked", lambda _port, _config: None)
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart", lambda **_k: {"ok": True, "skipped": True}
    )


def _git(repo: Path) -> None:
    for cmd in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True)  # noqa: S603, S607


def _project(tmp_path: Path) -> Path:
    repo = tmp_path / "recipes"
    (repo / "src" / "recipes").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "README.md").write_text("# Recipes\n\nA tiny recipe organiser.\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text('[project]\nname = "recipes"\n', encoding="utf-8")
    (repo / "src" / "recipes" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "recipes" / "cli.py").write_text("def main():\n    pass\n", encoding="utf-8")
    (repo / "tests" / "test_cli.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    _git(repo)
    return repo


def _run(argv: list[str], tmp_path: Path, repo: Path, capsys: pytest.CaptureFixture[str]) -> Any:
    rc = main(["--json", "--config", str(tmp_path / "c.toml"), *argv], env={}, cwd=repo)
    out = capsys.readouterr().out.strip().splitlines()
    assert rc == 0
    return json.loads(out[-1])["result"]


def test_fresh_project_init_register_pack_has_overview_and_general_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _project(tmp_path)
    (repo / "AGENTS.md").write_text("# Rules\n\nBe kind.\n", encoding="utf-8")
    result = _run(["init", "--yes", "--id", "recipes", str(repo)], tmp_path, repo, capsys)
    assert result["modules"]["written"] is True
    assert (repo / ".agentplane" / "modules.toml").is_file()

    bank = repo / ".agentplane" / "knowledge" / "entries.jsonl"
    bank.parent.mkdir(parents=True)
    bank.write_text(
        json.dumps(
            {
                "id": "ship-gotcha",
                "kind": "gotcha",
                "scopes": ["general"],
                "title": "Run the formatter",
                "summary": "Format before every commit.",
                "evidence": [{"path": "README.md", "start_line": 1, "end_line": 1}],
                "author": "ada",
                "status": "active",
                "verified_at": "2026-12-01T00:00:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    reg = _run(["agent", "register", "--id", "w1", "--role", "coding"], tmp_path, repo, capsys)
    text = reg["pack"]["text"]
    assert "A tiny recipe organiser." in text
    assert "python" in text and "test: pytest" in text
    assert "ship-gotcha" in text
    assert "Be kind." in text


def test_init_never_overwrites_an_existing_module_map(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _project(tmp_path)
    (repo / ".agentplane").mkdir()
    mine = '[modules.mine]\ntitle = "Mine"\nrole = "coding"\npaths = ["src/**"]\n'
    (repo / ".agentplane" / "modules.toml").write_text(mine, encoding="utf-8")
    result = _run(["init", "--yes", "--id", "recipes", str(repo)], tmp_path, repo, capsys)
    assert result["modules"]["written"] is False
    assert (repo / ".agentplane" / "modules.toml").read_text(encoding="utf-8") == mine


def test_init_without_yes_does_not_write_the_map_and_names_the_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _project(tmp_path)
    result = _run(["init", "--id", "recipes", str(repo)], tmp_path, repo, capsys)
    assert result["modules"]["next"] == "agentplane scan --accept"
    assert not (repo / ".agentplane" / "modules.toml").exists()
    # An agent without a terminal cannot accept the map.
    rc = main(
        ["--json", "--config", str(tmp_path / "c.toml"), "scan", "--accept"], env={}, cwd=repo
    )
    assert rc != 0
    capsys.readouterr()
    assert not (repo / ".agentplane" / "modules.toml").exists()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    _run(["scan", "--accept"], tmp_path, repo, capsys)
    assert (repo / ".agentplane" / "modules.toml").is_file()


def test_no_scan_skips_the_scan_and_the_map(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _project(tmp_path)
    result = _run(
        ["init", "--yes", "--no-scan", "--id", "recipes", str(repo)], tmp_path, repo, capsys
    )
    assert result["modules"]["skipped"] is True
    assert not (repo / ".agentplane" / "scan.json").exists()
    assert not (repo / ".agentplane" / "modules.toml").exists()


def test_interactive_init_asks_once_for_client_files_and_the_map(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts: list[str] = []
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda p: prompts.append(p) or "y")
    repo = _project(tmp_path)
    (repo / ".claude").mkdir()
    result = _run(["init", "--no-autostart", "--id", "recipes", str(repo)], tmp_path, repo, capsys)
    assert len(prompts) == 1 and "modules.toml" in prompts[0]
    assert result["modules"]["written"] is True


def test_init_survives_an_empty_repo_and_a_failed_scan(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    _git(empty)
    assert _run(["init", "--yes", "--id", "e", str(empty)], tmp_path, empty, capsys)
    notgit = tmp_path / "notgit"
    notgit.mkdir()
    result = _run(["init", "--yes", "--id", "n", str(notgit)], tmp_path, notgit, capsys)
    assert result["modules"]["ok"] is False
    assert not (notgit / ".agentplane" / "modules.toml").exists()
