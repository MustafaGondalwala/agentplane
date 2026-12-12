"""Onboarding quiz: can a chat answer about a module from its context pack alone?

A module passes when 9 of its 10 questions are answered and the pack is within
budget. No model is called. Without answers, the score is coverage: the expected
strings are in the pack text, which is necessary but not sufficient. With
answers, written by a chat that saw only the printed pack, the score is graded.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentplane.services.context import Pack, pack

__all__ = [
    "PASS_MARK",
    "QUESTIONS",
    "ModuleScore",
    "Question",
    "QuizError",
    "load_answers",
    "load_quiz",
    "quiz_prompt",
    "run_quiz",
    "stale_keys",
]

QUESTIONS = 10
PASS_MARK = 9
_AGENT = "quiz-probe"


class QuizError(ValueError):
    """The quiz or the answers file cannot be used."""


@dataclass(frozen=True, slots=True)
class Question:
    """One question, its answer key, and the repository lines the key comes from."""

    id: str
    ask: str
    expect: tuple[str, ...]
    source: str


@dataclass(frozen=True, slots=True)
class ModuleScore:
    """The result for one module."""

    module: str
    score: int
    total: int
    tokens: int
    budget: int
    missed: tuple[str, ...]

    @property
    def passed(self) -> bool:
        """True when enough questions are answered and the pack fits."""
        return self.score >= PASS_MARK and self.tokens <= self.budget


def load_quiz(path: Path) -> dict[str, tuple[Question, ...]]:
    """Read a quiz file: ``[[modules.<name>.questions]]``, exactly 10 per module."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise QuizError(f"cannot read quiz {path}: {exc}") from exc
    modules = data.get("modules")
    if not isinstance(modules, dict) or not modules:
        raise QuizError("quiz has no [modules.<name>] tables")
    out: dict[str, tuple[Question, ...]] = {}
    for name, table in modules.items():
        rows = table.get("questions") if isinstance(table, dict) else None
        if not isinstance(rows, list) or len(rows) != QUESTIONS:
            raise QuizError(f"module {name} needs exactly {QUESTIONS} questions")
        questions = tuple(_question(name, row) for row in rows)
        if len({item.id for item in questions}) != QUESTIONS:
            raise QuizError(f"module {name} repeats a question id")
        out[str(name)] = questions
    return out


def stale_keys(quiz: Mapping[str, tuple[Question, ...]], root: Path) -> list[str]:
    """Name every expected string that is no longer at its cited source.

    ``source`` is ``path``, ``path:line`` or ``path:start-end`` inside ``root``.
    The path itself counts, so an existing file grounds an answer that names it.
    """
    problems: list[str] = []
    for module, questions in quiz.items():
        for question in questions:
            cited = _cited_text(root, question.source)
            label = f"{module}/{question.id}"
            if cited is None:
                problems.append(f"{label}: source {question.source} cannot be read")
                continue
            problems.extend(
                f"{label}: {item!r} is not at {question.source}"
                for item in question.expect
                if _norm(item) not in cited
            )
    return problems


def load_answers(path: Path) -> dict[str, dict[str, str]]:
    """Read ``{"<module>": {"<question id>": "<answer>"}}``."""
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise QuizError(f"cannot read answers {path}: {exc}") from exc
    if not isinstance(data, dict) or not all(isinstance(item, dict) for item in data.values()):
        raise QuizError("answers must be an object of objects, keyed by module")
    return {
        str(module): {str(key): str(value) for key, value in rows.items()}
        for module, rows in data.items()
    }


def run_quiz(
    quiz_path: Path,
    *,
    root: Path,
    state_dir: Path,
    module: str | None = None,
    budget: int = 4000,
    answers: Mapping[str, Mapping[str, str]] | None = None,
) -> list[ModuleScore]:
    """Score each module by coverage, or by ``answers`` when given.

    A stale answer key raises instead of counting as a miss.
    """
    quiz = _select(load_quiz(quiz_path), module)
    problems = stale_keys(quiz, root)
    if problems:
        raise QuizError("stale answer key: " + "; ".join(problems))
    scores: list[ModuleScore] = []
    for name, questions, built in _packs(quiz, root=root, state_dir=state_dir, budget=budget):
        given = None if answers is None else answers.get(name, {})
        missed = tuple(
            question.id
            for question in questions
            if not _answered(question, built.text if given is None else given.get(question.id, ""))
        )
        scores.append(
            ModuleScore(
                module=name,
                score=len(questions) - len(missed),
                total=len(questions),
                tokens=built.tokens,
                budget=budget,
                missed=missed,
            )
        )
    return scores


def quiz_prompt(
    quiz_path: Path,
    *,
    root: Path,
    state_dir: Path,
    module: str | None = None,
    budget: int = 4000,
) -> list[dict[str, Any]]:
    """The pack and the questions for a chat to answer. The answer key is left out."""
    quiz = _select(load_quiz(quiz_path), module)
    return [
        {
            "module": name,
            "pack": built.text,
            "questions": [{"id": item.id, "ask": item.ask} for item in questions],
        }
        for name, questions, built in _packs(quiz, root=root, state_dir=state_dir, budget=budget)
    ]


def _question(module: str, row: object) -> Question:
    if not isinstance(row, dict):
        raise QuizError(f"module {module}: each question is a table")
    text = {key: row.get(key) for key in ("id", "ask", "source")}
    expect = row.get("expect")
    if not all(isinstance(value, str) and value.strip() for value in text.values()):
        raise QuizError(f"module {module}: a question needs id, ask and source")
    if not isinstance(expect, list) or not expect:
        raise QuizError(f"module {module}: question {text['id']} needs expect strings")
    if not all(isinstance(item, str) and item.strip() for item in expect):
        raise QuizError(f"module {module}: question {text['id']} has an empty expect string")
    return Question(
        id=str(text["id"]),
        ask=str(text["ask"]),
        expect=tuple(expect),
        source=str(text["source"]),
    )


def _select(
    quiz: dict[str, tuple[Question, ...]], module: str | None
) -> dict[str, tuple[Question, ...]]:
    if module is None:
        return quiz
    if module not in quiz:
        raise QuizError(f"quiz has no module {module}")
    return {module: quiz[module]}


def _packs(
    quiz: Mapping[str, tuple[Question, ...]], *, root: Path, state_dir: Path, budget: int
) -> Iterator[tuple[str, tuple[Question, ...], Pack]]:
    for name, questions in quiz.items():
        built = pack(_AGENT, module=name, budget=budget, root=root, state_dir=state_dir)
        yield name, questions, built


def _cited_text(root: Path, source: str) -> str | None:
    """The normalised text of the cited lines, or ``None`` when it cannot be read."""
    name, _, span = source.partition(":")
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        return None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        if span:
            first, _, last = span.partition("-")
            lines = lines[int(first) - 1 : int(last or first)]
    except (OSError, UnicodeError, ValueError):
        return None
    return _norm(" ".join([name, *lines]))


def _answered(question: Question, text: str) -> bool:
    body = _norm(text)
    return all(_norm(item) in body for item in question.expect)


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()
