"""Tests for repository scan (lane D1 / SC-1..SC-11)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from agentplane.cli.main import main
from agentplane.domain.scan import ScanError, is_excluded_path, language_for_path
from agentplane.services.scan import (
    file_symbols,
    render_scan_json,
    run_scan,
    write_scan_outputs,
)

TEMPLATE = Path(__file__).resolve().parents[1] / "fixtures" / "repos" / "mini_py"


def _git_repo_from_template(tmp_path: Path) -> Path:
    """Copy the fixture template and make it a real git repository."""
    repo = tmp_path / "mini_py"
    shutil.copytree(
        TEMPLATE,
        repo,
        ignore=shutil.ignore_patterns("FIXTURE.md", ".git"),
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "scan@test.local"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "scan-test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "fixture"], cwd=repo, check=True)
    return repo


@pytest.fixture()
def mini_repo(tmp_path: Path) -> Path:
    """Fresh git clone of the mini_py fixture template."""
    return _git_repo_from_template(tmp_path)


def test_is_excluded_path_matches_dir_segments() -> None:
    assert is_excluded_path("vendor/pkg/junk.py") is True
    assert is_excluded_path(".venv/lib/x.py") is True
    assert is_excluded_path("src/mini_py/util.py") is False
    assert is_excluded_path("pkg.egg-info/PKG-INFO") is True


def test_language_for_path() -> None:
    assert language_for_path("a/b.py") == "python"
    assert language_for_path("docs/x.md") == "markdown"
    assert language_for_path("Dockerfile") == "dockerfile"
    assert language_for_path("weird") == "other"


def test_scan_requires_git(tmp_path: Path) -> None:
    with pytest.raises(ScanError, match="not a git repository"):
        run_scan(tmp_path)


def test_fixture_inventory_matches_git_ls_files(mini_repo: Path) -> None:
    result = run_scan(mini_repo)
    listed = subprocess.run(
        ["git", "-C", str(mini_repo), "ls-files"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    assert sorted(f.path for f in result.files) == sorted(listed)


def test_fixture_excludes_vendor_and_venv_from_loc(mini_repo: Path) -> None:
    result = run_scan(mini_repo)
    by_path = {f.path: f for f in result.files}
    assert by_path["vendor/pkg/junk.py"].excluded is True
    assert by_path["vendor/pkg/junk.py"].lines == 0
    assert by_path[".venv/lib/x.py"].excluded is True
    assert by_path["src/mini_py/util.py"].excluded is False
    assert by_path["src/mini_py/util.py"].lines > 0


def test_fixture_python_symbols_and_argparse(mini_repo: Path) -> None:
    result = run_scan(mini_repo)
    names = {(s.path, s.name, s.kind) for s in result.symbols}
    assert ("src/mini_py/util.py", "add", "function") in names
    assert ("src/mini_py/cli.py", "Greeter", "class") in names
    assert ("src/mini_py/cli.py", "greet", "method") in names
    assert ("src/mini_py/cli.py", "hello", "argparse_command") in names
    assert ("src/mini_py/cli.py", "bye", "argparse_command") in names
    assert not any(s.path.startswith("vendor/") for s in result.symbols)


def test_fixture_docs_and_test_map(mini_repo: Path) -> None:
    result = run_scan(mini_repo)
    docs = {d.path: d for d in result.docs}
    assert "docs/guide.md" in docs
    assert docs["docs/guide.md"].title == "Mini guide"
    assert "./nope.md" in docs["docs/guide.md"].broken_links
    tests = {t.test_path: t for t in result.tests}
    assert "tests/test_util.py" in tests
    assert any(c.endswith("util.py") for c in tests["tests/test_util.py"].source_candidates)


def test_fixture_modules_proposed(mini_repo: Path) -> None:
    result = run_scan(mini_repo)
    names = [m.name for m in result.modules]
    assert "mini_py" in names
    assert "docs" in names
    assert "tests" in names


def test_determinism_two_runs_identical(mini_repo: Path) -> None:
    assert render_scan_json(run_scan(mini_repo)) == render_scan_json(run_scan(mini_repo))


def test_write_outputs_stay_under_agentplane(mini_repo: Path, tmp_path: Path) -> None:
    result = run_scan(mini_repo)
    state = tmp_path / "out" / ".agentplane"
    written = write_scan_outputs(result, state)
    for path in written.values():
        assert Path(path).is_relative_to(state)
        assert Path(path).is_file()
    payload = json.loads(Path(written["scan_json"]).read_text(encoding="utf-8"))
    assert "scanned_at" not in payload
    assert "timestamp" not in payload
    assert "files" in payload


def test_cli_scan_on_fixture(mini_repo: Path, tmp_path: Path) -> None:
    rc = main(["--json", "scan", str(mini_repo)], env={}, cwd=tmp_path)
    assert rc == 0
    out = mini_repo / ".agentplane" / "scan.json"
    assert out.is_file()
    first = out.read_text(encoding="utf-8")
    assert main(["--json", "scan", str(mini_repo)], env={}, cwd=tmp_path) == 0
    assert out.read_text(encoding="utf-8") == first


def test_file_symbols_lists_definitions_and_assigned_names(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text(
        "LIMIT = 3\nNAME: str = 'x'\n\n\nclass Box:\n    size: int = 0\n\n"
        "    def open(self) -> None:\n        local = 1\n",
        encoding="utf-8",
    )
    (tmp_path / "bad.py").write_text("def (:\n", encoding="utf-8")

    found = {(s.parent, s.name) for s in file_symbols(tmp_path, "m.py") or []}

    assert found == {
        ("", "LIMIT"),
        ("", "NAME"),
        ("", "Box"),
        ("Box", "size"),
        ("Box", "open"),
    }
    assert file_symbols(tmp_path, "bad.py") is None
    assert file_symbols(tmp_path, "gone.py") is None


def test_a_large_file_is_listed_but_not_read_and_max_files_caps(tmp_path: Path) -> None:
    import subprocess

    from agentplane.services.scan import run_scan

    (tmp_path / "big.py").write_text("x = 1\n" * 300000, encoding="utf-8")
    for i in range(5):
        (tmp_path / f"f{i}.py").write_text("y = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    full = run_scan(tmp_path)
    big = next(f for f in full.files if f.path == "big.py")
    assert big.size > 1024 * 1024 and big.lines == 0
    assert not any(s.path == "big.py" for s in full.symbols)
    capped = run_scan(tmp_path, max_files=3)
    assert len(capped.files) == 3
    assert "capped at 3 of 6" in capped.warnings[0]


def test_a_folder_with_one_code_file_is_a_module_and_one_with_one_note_is_not(
    tmp_path: Path,
) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "one.md").write_text("# one\n", encoding="utf-8")
    for command in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", "-C", str(tmp_path), *command], check=True)

    names = [module.name for module in run_scan(tmp_path).modules]

    assert names == ["app"]
