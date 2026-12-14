"""The packs built from the tracked files answer this repository's quiz (release check A2)."""

from __future__ import annotations

import json
import shutil
import tomllib
from pathlib import Path

import pytest

from agentplane.cli.main import main

ROOT = Path(__file__).resolve().parents[2]


def test_every_module_quiz_is_passed_from_tracked_files_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "copy"
    (repo / ".agentplane").mkdir(parents=True)
    shutil.copy(ROOT / "AGENTS.md", repo / "AGENTS.md")
    shutil.copy(ROOT / ".agentplane" / "modules.toml", repo / ".agentplane" / "modules.toml")
    quiz = ROOT / "tests" / "fixtures" / "quiz" / "agentplane.toml"
    # The answer key is checked against its source files, so the copy needs those too.
    modules = tomllib.loads(quiz.read_text(encoding="utf-8"))["modules"].values()
    for source in {question["source"] for module in modules for question in module["questions"]}:
        (repo / source).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / source, repo / source)
    argv = ["--json", "--as", "dev", "quiz", "--quiz", str(quiz)]

    code = main(argv, env={}, cwd=repo)

    modules = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["result"]["modules"]
    scores = {m["module"]: (m["score"], m["total"], m["missed"]) for m in modules}
    assert code == 0, scores
    assert scores["tests"][0] >= 9
