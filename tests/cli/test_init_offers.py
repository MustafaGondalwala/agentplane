"""``init`` builds the word index itself; old lessons are never imported unasked."""

from __future__ import annotations

import json
import subprocess
import sys
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import main
from agentplane.embeddings import get_provider
from agentplane.services.index import stored_providers
from agentplane.storage.db import read_connection
from agentplane.storage.repositories.settings import get_setting

START = datetime(2026, 12, 14, tzinfo=UTC)
LESSON_QUESTION = "Import 1 lessons?"


@pytest.fixture(autouse=True)
def _stub_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "agentplane.cli.main.start_detached",
        lambda **_kwargs: {"ok": True, "already": False, "pid": None, "detail": "", "next": None},
    )
    monkeypatch.setattr("agentplane.cli.main.port_blocked", lambda _port, _config: None)
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart", lambda **_k: {"ok": True, "skipped": True}
    )
    monkeypatch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
    # No real model: "auto" is the keyword-only provider here.
    monkeypatch.setattr(
        "agentplane.cli.init_offers.get_provider", lambda _name: get_provider("none")
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    (root / "knowledge").mkdir(parents=True)
    (root / "app.py").write_text("def run() -> None:\n    pass\n", encoding="utf-8")
    good = {
        "id": "keep",
        "kind": "gotcha",
        "scope": ["general"],
        "title": "Keep",
        "summary": "Watch this.",
        "evidence": ["app.py:1-2"],
        "author": "ada",
        "status": "active",
    }
    bad = {**good, "id": "gone\u001b[2J", "evidence": ["missing.py"]}
    (root / "knowledge" / "entries.jsonl").write_text(
        json.dumps(good) + "\n" + json.dumps(bad) + "\n", encoding="utf-8"
    )
    for cmd in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", "-C", str(root), *cmd], check=True)  # noqa: S603, S607
    return root


def _init(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    *flags: str,
    yes_to: tuple[str, ...] = (),
    tty: bool = True,
) -> tuple[dict[str, Any], list[str], str]:
    asked: list[str] = []

    def answer(prompt: str) -> str:
        asked.append(prompt)
        return "y" if prompt.startswith(("Set up", *yes_to)) else "n"

    monkeypatch.setattr(sys.stdin, "isatty", lambda: tty)
    monkeypatch.setattr("builtins.input", answer)
    rc = main(
        ["--json", "--config", str(tmp_path / "c.toml"), "init", str(repo), "--id", "demo", *flags],
        env={},
        cwd=tmp_path,
        clock=lambda: START,
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    offers = [q for q in asked if q.startswith(("Build", "Import"))]
    return json.loads(captured.out.strip().splitlines()[-1])["result"], offers, captured.err


def _bank(repo: Path) -> Path:
    return repo / ".agentplane" / "knowledge" / "entries.jsonl"


def test_the_word_index_is_built_without_a_question_or_a_model(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wanted: list[str] = []
    monkeypatch.setattr(
        "agentplane.cli.init_offers.get_provider",
        lambda name: wanted.append(name) or get_provider("none"),
    )

    result, asked, err = _init(tmp_path, repo, capsys, monkeypatch)

    assert [question.split("?")[0] for question in asked] == ["Import 1 lessons"]
    assert wanted == ["none"]
    assert result["index"]["built"] is True
    assert result["index"]["provider"] == "none"
    assert result["index"]["chunks_total"] > 0
    assert result["lessons"]["imported"] == 0
    assert result["lessons"]["refused"] == 1
    assert "refused line 2 gone?[2J: evidence is not a file" in err
    assert "1 stored no line hash" in err
    assert not _bank(repo).exists()


def test_a_yes_imports_the_good_lesson_once(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    both = (LESSON_QUESTION,)

    result, _, _ = _init(tmp_path, repo, capsys, monkeypatch, yes_to=both)

    assert result["lessons"]["imported"] == 1
    assert json.loads(_bank(repo).read_text(encoding="utf-8"))["id"] == "keep"

    again, asked, _ = _init(tmp_path, repo, capsys, monkeypatch, yes_to=both)

    assert [question for question in asked if question.startswith("Import")] == []
    assert again["lessons"]["already_present"] == 1


@pytest.mark.parametrize(
    ("flags", "tty"),
    [(("--yes", "--no-autostart"), True), (("--yes", "--no-autostart"), False)],
)
def test_without_a_question_nothing_is_imported(
    flags: tuple[str, ...],
    tty: bool,
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, asked, err = _init(tmp_path, repo, capsys, monkeypatch, *flags, tty=tty)

    assert asked == []
    assert result["index"]["built"] is True
    assert result["lessons"]["imported"] == 0
    assert f"next, in a terminal: agentplane init {repo} --lessons {repo}" in err
    assert not _bank(repo).exists()


def test_index_flag_builds_without_asking_and_lessons_names_another_file(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = tmp_path / "old.jsonl"
    (repo / "knowledge" / "entries.jsonl").rename(other)

    result, asked, _ = _init(
        tmp_path,
        repo,
        capsys,
        monkeypatch,
        *["--yes", "--no-autostart", "--index", "--lessons", "old.jsonl"],
        tty=False,
    )

    assert asked == []
    assert result["index"]["built"] is True
    assert result["lessons"]["source"] == str(other)


def test_no_lessons_file_means_no_lesson_offer(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (repo / "knowledge" / "entries.jsonl").unlink()

    result, asked, _ = _init(tmp_path, repo, capsys, monkeypatch)

    assert "lessons" not in result
    assert asked == []


def test_no_scan_builds_no_index_and_names_the_next_command(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, _, err = _init(tmp_path, repo, capsys, monkeypatch, "--no-scan")

    assert result["index"] == {"built": False, "next": "agentplane index"}
    assert "search index not built. next: agentplane index" in err
    assert not (repo / ".agentplane" / "index.db").exists()


def test_init_again_keeps_the_vectors_of_the_index(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "agentplane.cli.init_offers.get_provider",
        lambda name: get_provider("stub" if name == "auto" else name),
    )
    state = repo / ".agentplane"
    _init(tmp_path, repo, capsys, monkeypatch, "--index")
    assert stored_providers(state) == {"stub"}

    again, _, _ = _init(tmp_path, repo, capsys, monkeypatch)

    assert again["index"]["built"] is True
    assert "stub" in stored_providers(state)


def test_a_missing_lessons_file_is_refused_before_anything_is_written(
    tmp_path: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = main(
        ["--config", str(tmp_path / "c.toml"), "init", str(repo), "--lessons", "nope.jsonl"],
        env={},
        cwd=tmp_path,
        clock=lambda: START,
    )

    assert rc == 1
    assert "lessons file not found" in capsys.readouterr().err
    assert not (repo / ".agentplane").exists()


def test_a_failed_build_or_import_does_not_fail_init(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("model is gone")

    monkeypatch.setattr("agentplane.cli.init_offers.index_service.sync_index", broken)
    (repo / "knowledge" / "entries.jsonl").write_bytes(b"\xff\xfe")

    result, _, err = _init(tmp_path, repo, capsys, monkeypatch)

    assert result["index"]["detail"] == "model is gone"
    assert result["lessons"]["imported"] == 0
    assert "could not be read" in err


def test_a_busy_local_model_skips_the_build(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("agentplane.cli.init_offers.loads_local_model", lambda _name: True)
    monkeypatch.setattr("agentplane.cli.init_offers.model_slot", lambda _path: nullcontext(False))

    result, _, err = _init(tmp_path, repo, capsys, monkeypatch, "--index")

    assert result["index"] == {"built": False, "next": "agentplane index"}
    assert "another local model job" in err


def test_many_refused_lessons_are_summed_up(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (repo / "knowledge" / "entries.jsonl").write_text("x\n" * 23, encoding="utf-8")

    result, asked, err = _init(tmp_path, repo, capsys, monkeypatch)

    assert result["lessons"]["refused"] == 23
    assert "and 3 more refused" in err
    assert asked == []


def test_a_lesson_with_broken_text_is_refused_and_the_others_are_imported(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = repo / "knowledge" / "entries.jsonl"
    good = source.read_text(encoding="utf-8").splitlines()[0]
    broken = json.dumps({**json.loads(good), "id": "cut", "summary": "bad \ud800"})
    source.write_text(f"{good}\n{broken}\n", encoding="utf-8")

    result, _, err = _init(tmp_path, repo, capsys, monkeypatch, yes_to=(LESSON_QUESTION,))

    assert result["lessons"]["imported"] == 1
    assert result["lessons"]["refused"] == 1
    assert "refused line 2 cut: the lesson holds characters that are not valid text" in err


PROTECTED_QUESTION = "Which files decide who may do what?"


def _decider_repo(repo: Path) -> Path:
    (repo / "src").mkdir()
    (repo / "src" / "Roles.py").write_text("ADMIN = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)  # noqa: S603, S607
    return repo


def _protected_init(
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    typed: str,
    *flags: str,
    tty: bool = True,
    then: str = "",
) -> tuple[dict[str, Any], int, str]:
    asked: list[str] = []

    def answer(prompt: str) -> str:
        if prompt.startswith(PROTECTED_QUESTION):
            asked.append(prompt)
            return typed
        if prompt.startswith("Separate paths with commas"):
            asked.append(prompt)
            return then
        return "y" if prompt.startswith("Set up") else "n"

    monkeypatch.setattr(sys.stdin, "isatty", lambda: tty)
    monkeypatch.setattr("builtins.input", answer)
    rc = main(
        ["--json", "--config", str(tmp_path / "c.toml"), "init", str(repo), "--id", "demo", *flags],
        env={},
        cwd=tmp_path,
        clock=lambda: START,
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    result = json.loads(captured.out.strip().splitlines()[-1])["result"]
    return result["protected"], len(asked), captured.err


def _held(repo: Path) -> str:
    with read_connection(repo / ".agentplane") as conn:
        return get_setting(conn, "protected.paths")


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("y", "src/Roles.py"),
        ("Yes please", "src/Roles.py"),
        (" src/Access.py, ops/** ", "src/Access.py,ops/**"),
        ("'src/a.py', \"src/b.py\"", "src/a.py,src/b.py"),
    ],
)
def test_what_the_human_confirms_or_types_is_stored_and_not_asked_again(
    typed: str,
    stored: str,
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _decider_repo(repo)

    result, asked, err = _protected_init(tmp_path, repo, capsys, monkeypatch, typed)

    assert asked == 1
    assert "  src/Roles.py" in err
    assert result == {"paths": stored.split(",")}
    assert _held(repo) == stored

    again, asked, _ = _protected_init(tmp_path, repo, capsys, monkeypatch, "other.py")

    assert asked == 0
    assert again == {"paths": stored.split(",")}
    assert _held(repo) == stored


@pytest.mark.parametrize("typed", ["", "n", "no", "No thanks", "none", "../up"])
def test_no_answer_or_a_bad_one_stores_nothing(
    typed: str,
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, _, err = _protected_init(tmp_path, _decider_repo(repo), capsys, monkeypatch, typed)

    assert result["paths"] == []
    assert "settings set protected.paths" in result["next"]
    assert "settings set protected.paths" in err
    assert _held(repo) == ""


@pytest.mark.parametrize(
    ("flags", "tty"),
    [(("--yes", "--no-autostart"), True), (("--yes", "--no-autostart"), False)],
)
def test_without_a_question_nothing_is_protected_by_init(
    flags: tuple[str, ...],
    tty: bool,
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, asked, err = _protected_init(
        tmp_path, _decider_repo(repo), capsys, monkeypatch, "y", *flags, tty=tty
    )

    assert asked == 0
    assert result["paths"] == []
    assert "the human in a terminal" in err
    assert _held(repo) == ""


@pytest.mark.parametrize("typed", ["src/a.py src/b.py", "src/a.py;src/b.py", '"a.py" "b.py"'])
@pytest.mark.parametrize(("then", "stored"), [("src/a.py,src/b.py", True), ("a.py b.py", False)])
def test_paths_without_commas_are_asked_for_once_more(
    typed: str,
    then: str,
    stored: bool,
    tmp_path: Path,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, asked, err = _protected_init(
        tmp_path, _decider_repo(repo), capsys, monkeypatch, typed, then=then
    )

    assert asked == 2
    assert _held(repo) == (then if stored else "")
    assert result["paths"] == (then.split(",") if stored else [])
    assert ("settings set protected.paths" in err) is not stored
