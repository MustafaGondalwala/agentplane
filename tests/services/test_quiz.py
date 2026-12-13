"""The onboarding quiz scores a context pack against a grounded answer key."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.domain.modules import parse_modules
from agentplane.services.quiz import (
    QuizError,
    load_answers,
    load_quiz,
    quiz_prompt,
    run_quiz,
    stale_keys,
)

_FACTS = [f"fact number {n}" for n in range(10)]


def _quiz(facts: list[str], *, source: str = "AGENTS.md") -> str:
    return "".join(
        f'[[modules.cards.questions]]\nid = "q{n}"\nask = "What is item {n}?"\n'
        f'expect = ["{fact}"]\nsource = "{source}"\n'
        for n, fact in enumerate(facts)
    )


def _repo(tmp_path: Path, *, rules: list[str], quiz: str | None = None) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    root.mkdir(exist_ok=True)
    (root / "AGENTS.md").write_text("\n".join(rules) + "\n", encoding="utf-8")
    path = root / "quiz.toml"
    path.write_text(_quiz(_FACTS) if quiz is None else quiz, encoding="utf-8")
    return root, path


def test_coverage_passes_when_the_pack_holds_the_answers(tmp_path: Path) -> None:
    root, path = _repo(tmp_path, rules=_FACTS)
    [score] = run_quiz(path, root=root, state_dir=tmp_path / "state")
    assert (score.score, score.total, score.missed, score.passed) == (10, 10, (), True)
    assert score.tokens <= score.budget


def test_a_small_budget_fails_and_names_the_missed_questions(tmp_path: Path) -> None:
    root, path = _repo(tmp_path, rules=_FACTS)
    [score] = run_quiz(path, root=root, state_dir=tmp_path / "state", budget=40, module="cards")
    assert not score.passed
    assert "q9" in score.missed


def test_graded_answers_need_nine_of_ten(tmp_path: Path) -> None:
    root, path = _repo(tmp_path, rules=_FACTS)
    state = tmp_path / "state"
    answers = tmp_path / "answers.json"
    rows = ", ".join(f'"q{n}": "It is Fact  Number {n}."' for n in range(9))
    answers.write_text(f'{{"cards": {{{rows}}}}}', encoding="utf-8")
    [nine] = run_quiz(path, root=root, state_dir=state, answers=load_answers(answers))
    [none] = run_quiz(path, root=root, state_dir=state, answers={})
    assert (nine.score, nine.missed, nine.passed) == (9, ("q9",), True)
    assert (none.score, none.passed) == (0, False)


def test_the_prompt_never_carries_the_answer_key(tmp_path: Path) -> None:
    root, path = _repo(tmp_path, rules=["nothing to see"], quiz=_quiz(_FACTS, source="facts.md"))
    [prompt] = quiz_prompt(path, root=root, state_dir=tmp_path / "state")
    assert prompt["module"] == "cards"
    assert "nothing to see" in prompt["pack"]
    assert prompt["questions"][0] == {"id": "q0", "ask": "What is item 0?"}
    assert "fact number" not in str(prompt)


def test_a_stale_key_is_an_error_not_a_miss(tmp_path: Path) -> None:
    root, path = _repo(tmp_path, rules=_FACTS[:9])
    with pytest.raises(QuizError, match="cards/q9"):
        run_quiz(path, root=root, state_dir=tmp_path / "state")


def test_sources_are_cited_lines_inside_the_repo(tmp_path: Path) -> None:
    root, path = _repo(tmp_path, rules=_FACTS)
    assert stale_keys(load_quiz(path), root) == []
    for source, ok in (("AGENTS.md:1-10", True), ("AGENTS.md:1", False)):
        path.write_text(_quiz(_FACTS, source=source), encoding="utf-8")
        assert (stale_keys(load_quiz(path), root) == []) is ok
    named = _quiz(_FACTS).replace('["fact number 0"]', '["agents.md"]')
    path.write_text(named, encoding="utf-8")
    assert stale_keys(load_quiz(path), root) == []
    for source in ("../outside.md", "missing.md", "AGENTS.md:x"):
        path.write_text(_quiz(_FACTS, source=source), encoding="utf-8")
        assert "cannot be read" in stale_keys(load_quiz(path), root)[0]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("not toml [", "cannot read quiz"),
        ("", "no \\[modules"),
        (_quiz(_FACTS[:9]), "exactly 10"),
        (_quiz(_FACTS).replace('id = "q9"', 'id = "q0"'), "repeats"),
        (_quiz(_FACTS).replace('ask = "What is item 3?"', 'ask = ""'), "needs id, ask"),
        (_quiz(_FACTS).replace('["fact number 3"]', "[]"), "needs expect"),
        (_quiz(_FACTS).replace('["fact number 3"]', '[""]'), "empty expect"),
        ("[modules.cards]\nquestions = [1,2,3,4,5,6,7,8,9,10]\n", "is a table"),
    ],
)
def test_a_bad_quiz_is_refused(tmp_path: Path, body: str, message: str) -> None:
    path = tmp_path / "quiz.toml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(QuizError, match=message):
        load_quiz(path)


def test_bad_answers_and_unknown_module_are_refused(tmp_path: Path) -> None:
    root, path = _repo(tmp_path, rules=_FACTS)
    answers = tmp_path / "answers.json"
    for body, message in (("nope", "cannot read"), ('{"cards": 1}', "object of objects")):
        answers.write_text(body, encoding="utf-8")
        with pytest.raises(QuizError, match=message):
            load_answers(answers)
    with pytest.raises(QuizError, match="no module other"):
        run_quiz(path, root=root, state_dir=tmp_path / "state", module="other")


def test_the_shipped_quiz_keys_name_things_their_files_still_say() -> None:
    repo = Path(__file__).resolve().parents[2]
    quiz = load_quiz(repo / "tests" / "fixtures" / "quiz" / "agentplane.toml")
    assert stale_keys(quiz, repo) == []


def test_the_shipped_quiz_modules_have_a_brief_in_the_tracked_map(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[2]
    quiz = repo / "tests" / "fixtures" / "quiz" / "agentplane.toml"
    mapped = parse_modules((repo / ".agentplane" / "modules.toml").read_text(encoding="utf-8"))

    assert [name for name in load_quiz(quiz) if mapped.get(name) is None] == []
    scores = run_quiz(quiz, root=repo, state_dir=tmp_path / "state")
    # Floors, not the pass mark: `tests` answers 8 from tracked files and must not be padded.
    floors = {"agentplane": 9, "tests": 8, "ui": 9}
    assert [(m.module, m.missed) for m in scores if m.score < floors[m.module]] == []
    assert [m.module for m in scores if m.tokens > m.budget] == []
