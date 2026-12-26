"""Work is small or big by rule; whatever cannot be classified is big."""

from __future__ import annotations

import pytest

from agentplane.domain.work_size import MAX_FILES, MAX_LINES, Change, change_size, plan_size

BUILT = ("src/app/web",)
CODE = [f"src/app/m{n}.py" for n in range(MAX_FILES)]


def test_five_files_are_small_and_six_are_big() -> None:
    assert plan_size(CODE)["size"] == "small"
    six = plan_size([*CODE, "src/app/more.py"])
    assert six == {"size": "big", "reason": "Big: 6 files outside tests and docs, over 5."}


def test_tests_docs_and_change_notes_are_not_counted() -> None:
    files = [*CODE, "tests/test_a.py", "docs/guide.txt", "changes/x.md", "docs/a/b.rst"]
    assert plan_size(files)["size"] == "small"


@pytest.mark.parametrize(
    "path",
    [
        "AGENTS.md",
        ".github/workflows/ci.yml",
        ".env",
        "src/app/migrations/0002.py",
        "Dockerfile",
        "pyproject.toml",
        ".gitignore",
        "src/app/auth.py",
    ],
)
def test_a_protected_file_makes_work_big(path: str) -> None:
    answer = plan_size([path])
    assert answer["size"] == "big"
    assert path in answer["reason"]


def test_a_file_on_the_project_list_makes_work_big() -> None:
    assert plan_size(["src/app/m0.py"], extra=("src/app",))["size"] == "big"


@pytest.mark.parametrize(
    "entry",
    [
        "",
        "src/*.py",
        "src/**",
        "./src/app",
        "src/app/",
        "src\\app",
        "new/pkg/",
        ".",
        "and other files",
    ],
)
def test_an_entry_that_names_no_single_file_is_big(entry: str) -> None:
    assert plan_size([entry], folders={"src/app"})["size"] == "big"


def test_an_empty_plan_is_big() -> None:
    assert plan_size([])["size"] == "big"


def test_a_built_output_folder_is_known_and_not_counted() -> None:
    files = [*CODE, "src/app/web"]
    assert plan_size(files, built=BUILT, folders={"src/app/web"})["size"] == "small"


def _size(*changes: Change, planned: tuple[str, ...] = ("src/app/m0.py",)) -> dict[str, str]:
    return change_size(changes, planned=planned, built=BUILT)


def test_the_line_limit_counts_code_only() -> None:
    at_limit = Change("src/app/m0.py", MAX_LINES)
    assert _size(at_limit, Change("tests/test_a.py", 900))["size"] == "small"
    assert _size(Change("src/app/m0.py", MAX_LINES + 1))["size"] == "big"


def test_lines_that_cannot_be_counted_are_big() -> None:
    assert _size(Change("src/app/m0.py", None))["size"] == "big"


def test_a_deleted_file_or_test_is_big() -> None:
    assert _size(Change("src/app/m0.py", 3, deleted=True))["size"] == "big"
    gone = Change("tests/test_a.py", 3, deleted=True)
    answer = _size(Change("src/app/m0.py", 1), gone)
    assert answer == {"size": "big", "reason": "Big: the test tests/test_a.py is deleted."}


@pytest.mark.parametrize("path", ["src/app/test_x.py", "src/conftest.py", "src/app/x.spec.ts"])
def test_an_unplanned_file_only_named_like_a_test_is_not_a_test(path: str) -> None:
    answer = _size(Change(path, 999))
    assert answer["size"] == "big"
    assert answer["reason"].endswith("not in the approved plan.")


def test_an_unplanned_file_is_big_and_an_unplanned_test_is_not() -> None:
    assert _size(Change("src/app/other.py", 1))["reason"].endswith("not in the approved plan.")
    assert _size(Change("tests/test_new.py", 1))["size"] == "small"


def test_a_built_output_is_free_only_when_the_plan_declared_it() -> None:
    built = (
        Change("src/app/web/a.js", None),
        Change("src/app/web/old.js", 900, deleted=True),
    )
    code = Change("src/app/m0.py", 1)
    assert _size(code, *built, planned=("src/app/m0.py", "src/app/web/"))["size"] == "small"
    assert _size(code, *built)["size"] == "big"


def test_no_change_at_all_is_big() -> None:
    assert _size()["size"] == "big"


@pytest.mark.parametrize(
    "path",
    [
        "docs/build.py",
        "src/app/changes/apply.py",
        "src/docs/render.py",
        "src/docs/a.md",
        "README.md",
    ],
)
def test_only_top_level_documents_go_uncounted(path: str) -> None:
    assert _size(Change(path, 900), planned=(path,))["size"] == "big"


def test_documents_are_not_counted_by_lines() -> None:
    pages = ("docs/a.md", "docs/b.txt", "changes/x.md")
    changes = [Change(path, None) for path in pages]
    answer = _size(Change("src/app/m0.py", 1), *changes, planned=(*pages, "src/app/m0.py"))
    assert answer["size"] == "small"


def test_one_file_and_one_line_are_singular() -> None:
    assert plan_size(["src/app/m0.py"])["reason"].startswith("Small: 1 file outside")
    assert _size(Change("src/app/m0.py", 1))["reason"].startswith("Small: 1 changed line outside")


@pytest.mark.parametrize("path", ["src/app/test_x.py", "src/app/conftest.py"])
def test_a_planned_folder_does_not_make_a_file_named_like_a_test_a_test(path: str) -> None:
    planned = ("src/app/m0.py", "src/app/")
    answer = _size(Change(path, 999), planned=planned)
    assert answer == {
        "size": "big",
        "reason": "Big: 999 changed lines outside tests and docs, over 300.",
    }


def test_files_named_like_tests_in_a_planned_folder_count_as_files() -> None:
    changes = [Change(f"src/app/test_{n}.py", 1) for n in range(MAX_FILES + 1)]
    answer = _size(*changes, planned=("src/app/**",))
    assert answer == {"size": "big", "reason": "Big: 6 files outside tests and docs, over 5."}


def test_a_test_the_plan_names_by_its_path_and_one_under_tests_stay_uncounted() -> None:
    changes = (
        Change("src/app/m0.py", 1),
        Change("src/app/test_m0.py", 900),
        Change("tests/test_a.py", 900),
        Change("test/test_b.py", 900),
    )
    planned = ("src/app/m0.py", "./src/app/test_m0.py")
    assert _size(*changes, planned=planned)["size"] == "small"


def test_a_plan_uses_the_file_limit_it_is_given() -> None:
    six = [*CODE, "src/app/more.py"]
    assert plan_size(six, max_files=6)["size"] == "small"
    seven = plan_size([*six, "src/app/extra.py"], max_files=6)
    assert seven == {"size": "big", "reason": "Big: 7 files outside tests and docs, over 6."}


def test_a_change_uses_the_line_limit_it_is_given() -> None:
    assert (
        change_size([Change("src/app/m0.py", 10)], planned=("src/app/m0.py",), max_lines=10)["size"]
        == "small"
    )
    over = change_size([Change("src/app/m0.py", 11)], planned=("src/app/m0.py",), max_lines=10)
    assert over == {
        "size": "big",
        "reason": "Big: 11 changed lines outside tests and docs, over 10.",
    }
