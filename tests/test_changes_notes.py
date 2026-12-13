"""The change-note script: what a pull request must bring, and how a release builds them."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "changes.py"
CHANGELOG = """# Changelog

## [1.0.0] - Unreleased

### Changed
- old change

### Fixed
- old fix

## [0.1.0]

### Added
- first
"""


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("change_notes", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


changes = _load()


def _git(root: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed program, test data
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],  # noqa: S607
        cwd=root,
        check=True,
        capture_output=True,
    )


def _write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _commit(root: Path) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "step")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, "CHANGELOG.md", CHANGELOG)
    _write(tmp_path, "changes/README.md", "how to write a note\n")
    _commit(tmp_path)
    _git(tmp_path, "switch", "-qc", "work")
    return tmp_path


def _check(repo: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = changes.main(["--root", str(repo), "check", "--base", "main"])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


@pytest.mark.parametrize(
    ("note", "code", "says"),
    [
        ("kind: fixed\nIt works.\n", 0, "change note found"),
        ("Kind: Added\nA thing.\n", 0, "change note found"),
        ("kind: none\nOnly a test changed.\n", 0, "change note found"),
        ("﻿kind: fixed\nÄnderung ✓\n", 0, "change note found"),
        ("", 1, "the first line must be"),
        ("It works.\n", 1, "the first line must be"),
        ("kind: better\nIt works.\n", 1, "the first line must be"),
        ("kind: fixed\n\n", 1, "write the entry text"),
        ("kind: none\n", 1, "say why"),
    ],
)
def test_check_judges_the_note(
    repo: Path, capsys: pytest.CaptureFixture[str], note: str, code: int, says: str
) -> None:
    _write(repo, "changes/one.md", note)
    _commit(repo)
    got, output = _check(repo, capsys)
    assert got == code
    assert says in output


def test_check_needs_a_note_and_says_how(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "code.py", "x = 1\n")
    _write(repo, "changes/README.md", "edited\n")
    _commit(repo)
    code, output = _check(repo, capsys)
    assert code == 1
    assert "no change note" in output
    assert "changes/<name>.md" in output
    assert "git add" not in output
    _write(repo, "changes/later.md", "kind: fixed\nNot committed.\n")
    assert "git add" in _check(repo, capsys)[1]


def test_a_note_already_on_the_base_does_not_count(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(repo, "switch", "-q", "main")
    _write(repo, "changes/theirs.md", "kind: fixed\nTheirs.\n")
    _commit(repo)
    _git(repo, "switch", "-qc", "mine")
    _write(repo, "code.py", "x = 1\n")
    _commit(repo)
    assert _check(repo, capsys)[0] == 1


def test_deleting_a_note_alone_is_not_enough_but_a_release_build_is(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(repo, "switch", "-q", "main")
    _write(repo, "changes/theirs.md", "kind: fixed\nTheirs.\n")
    _commit(repo)
    _git(repo, "switch", "-qc", "release")
    (repo / "changes" / "theirs.md").unlink()
    _commit(repo)
    assert _check(repo, capsys)[0] == 1
    _write(repo, "CHANGELOG.md", CHANGELOG + "- Theirs.\n")
    _commit(repo)
    code, output = _check(repo, capsys)
    assert code == 0
    assert "release build" in output


def test_check_reports_an_unknown_base(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = changes.main(["--root", str(repo), "check", "--base", "nowhere"])
    assert code == 1
    assert "cannot compare with nowhere" in capsys.readouterr().err


def test_build_fills_the_unreleased_section_once(repo: Path) -> None:
    _write(repo, "changes/a.md", "kind: fixed\nFirst line\nsecond line.\n")
    _write(repo, "changes/b.md", "kind: fixed\n- Another fix.\n")
    _write(repo, "changes/c.md", "kind: removed\nGone.\n")
    _write(repo, "changes/d.md", "kind: none\nNothing to see.\n")
    assert changes.main(["--root", str(repo), "build"]) == 0
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "### Fixed\n- First line second line.\n- Another fix.\n- old fix\n" in text
    assert "- old fix\n\n### Removed\n- Gone.\n\n## [0.1.0]" in text
    assert "Nothing to see" not in text
    assert [p.name for p in (repo / "changes").iterdir()] == ["README.md"]
    assert changes.main(["--root", str(repo), "build"]) == 0
    assert (repo / "CHANGELOG.md").read_text(encoding="utf-8") == text


def test_build_adds_a_heading_when_the_section_is_the_last(repo: Path) -> None:
    _write(repo, "CHANGELOG.md", "# Changelog\n\n## Unreleased\n")
    _write(repo, "changes/a.md", "kind: added\nNew.\n")
    changes.build(repo)
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert text == "# Changelog\n\n## Unreleased\n\n### Added\n- New.\n"


@pytest.mark.parametrize(
    ("changelog", "note", "says"),
    [
        (CHANGELOG, "kind: broken\nx\n", "the first line must be"),
        ("# Changelog\n\n## [0.1.0]\n", "kind: fixed\nx\n", "Unreleased"),
    ],
)
def test_build_changes_nothing_when_something_is_wrong(
    repo: Path, capsys: pytest.CaptureFixture[str], changelog: str, note: str, says: str
) -> None:
    _write(repo, "CHANGELOG.md", changelog)
    _write(repo, "changes/a.md", "kind: fixed\nGood.\n")
    _write(repo, "changes/b.md", note)
    assert changes.main(["--root", str(repo), "build"]) == 1
    assert says in capsys.readouterr().err
    assert (repo / "CHANGELOG.md").read_text(encoding="utf-8") == changelog
    assert (repo / "changes" / "a.md").is_file()


def test_a_linked_note_is_refused_by_check_and_build(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = tmp_path_factory.mktemp("outside") / "secret.md"
    outside.write_text("kind: fixed\nNot for the changelog.\n", encoding="utf-8")
    (repo / "changes" / "linked.md").symlink_to(outside)
    _commit(repo)
    code, output = _check(repo, capsys)
    assert code == 1 and "regular file" in output
    assert changes.main(["--root", str(repo), "build"]) == 1
    assert (repo / "CHANGELOG.md").read_text(encoding="utf-8") == CHANGELOG


@pytest.mark.parametrize("failing", ["unlink", "replace"])
def test_a_build_that_stops_half_way_leaves_everything_as_it_was(
    repo: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    _write(repo, "changes/a.md", "kind: fixed\nOne.\n")
    _write(repo, "changes/b.md", "kind: fixed\nTwo.\n")
    real = getattr(Path, failing)

    def stop(self: Path, *args: object, **kwargs: object) -> object:
        if self.name == "b.md" or failing == "replace":
            raise PermissionError("read only")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, failing, stop)
    assert changes.main(["--root", str(repo), "build"]) == 1
    monkeypatch.undo()
    assert (repo / "CHANGELOG.md").read_text(encoding="utf-8") == CHANGELOG
    assert sorted(p.name for p in (repo / "changes").iterdir()) == ["README.md", "a.md", "b.md"]
    assert not list(repo.glob(".changelog-*"))
    assert changes.main(["--root", str(repo), "build"]) == 0
    assert (repo / "CHANGELOG.md").read_text(encoding="utf-8").count("- One.") == 1
