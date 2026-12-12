"""Knowledge helpers and the entry and report validators (domain/knowledge.py)."""

from __future__ import annotations

from agentplane.domain.knowledge import (
    CHANNEL,
    SUMMARY_MAX,
    match_contract,
    rel_path,
    validate_entry,
    validate_report,
    validate_status_event,
)

_HASH = "ab" * 32


def _entry(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "kind": "gotcha",
        "scopes": ["api"],
        "title": "A gotcha",
        "summary": "Watch this.",
        "evidence": [{"path": "src/x.py", "line_hash": _HASH}],
        "author": "ap-context",
        "status": "proposed",
    }
    base.update(overrides)
    return base


def test_rel_path_strips_the_first_matching_root() -> None:
    assert rel_path("/repo/src/x.py", ["/repo"]) == "src/x.py"
    assert rel_path("./src/x.py") == "src/x.py"
    assert rel_path("src/x.py", ["/elsewhere"]) == "src/x.py"


def test_match_contract_keeps_input_order_and_drops_duplicates() -> None:
    files = ["docs/a.md", "src/x.py", "docs/a.md", "docs/b.md"]
    assert match_contract(files, ["docs/*.md"]) == ["docs/a.md", "docs/b.md"]
    assert match_contract(files, []) == []


def test_knowledge_constants() -> None:
    assert CHANNEL == "knowledge"
    assert SUMMARY_MAX == 600


def test_entry_accepts_a_proposed_gotcha_and_omits_unset_fields() -> None:
    result = validate_entry(_entry())
    assert result.ok
    assert result.entry is not None
    assert result.entry.evidence[0].line_hash == _HASH
    assert result.entry.as_dict() == {
        "kind": "gotcha",
        "scopes": ["api"],
        "title": "A gotcha",
        "summary": "Watch this.",
        "evidence": [{"path": "src/x.py", "line_hash": _HASH}],
        "author": "ap-context",
        "status": "proposed",
    }


def test_active_contract_with_a_hashed_line_range() -> None:
    result = validate_entry(
        _entry(
            kind="contract",
            status="active",
            subject="api.v1.threads",
            verified_at="2026-12-12T06:01:26Z",
            id="api-threads-v1",
            evidence=[{"ref": "src/x.py:10-20", "line_hash": _HASH.upper()}],
        )
    )
    assert result.ok
    assert result.entry is not None
    body = result.entry.as_dict()
    assert body["subject"] == "api.v1.threads"
    assert body["verified_at"] == "2026-12-12T06:01:26Z"
    assert body["evidence"] == [
        {"path": "src/x.py", "start_line": 10, "end_line": 20, "line_hash": _HASH}
    ]


def test_entry_rejects_shape_errors() -> None:
    assert validate_entry([]).errors == ("entry must be an object",)  # type: ignore[arg-type]
    assert any("kind" in error for error in validate_entry(_entry(kind="note")).errors)
    assert any("scopes" in error for error in validate_entry(_entry(scopes=[])).errors)
    assert any("summary" in error for error in validate_entry(_entry(summary="x" * 601)).errors)
    assert validate_entry(_entry(summary="x" * 600)).ok
    assert any("verified_at" in error for error in validate_entry(_entry(status="active")).errors)
    assert any("subject" in error for error in validate_entry(_entry(kind="contract")).errors)
    assert any("subject" in error for error in validate_entry(_entry(subject="nospace")).errors)
    assert any(
        "line_hash" in error for error in validate_entry(_entry(evidence=["src/x.py"])).errors
    )
    assert any(
        "relative file path" in error
        for error in validate_entry(
            _entry(evidence=[{"path": "../x.py", "line_hash": _HASH}])
        ).errors
    )
    assert any(
        "line range" in error
        for error in validate_entry(
            _entry(
                evidence=[{"path": "src/x.py", "start_line": 8, "end_line": 2, "line_hash": _HASH}]
            )
        ).errors
    )
    assert any(
        "line range" in error
        for error in validate_entry(
            _entry(
                evidence=[
                    {"path": "src/x.py", "start_line": True, "end_line": 2, "line_hash": _HASH}
                ]
            )
        ).errors
    )
    assert any("id" in error for error in validate_entry(_entry(id="has space")).errors)
    assert any(
        "ISO-8601" in error for error in validate_entry(_entry(verified_at="yesterday")).errors
    )


def test_report_requires_a_reason_when_nothing_was_learned() -> None:
    result = validate_report({"candidates": [], "none_reason": "Nothing new.", "used": []})
    assert result.ok
    assert result.report is not None
    assert result.report.as_dict()["none_reason"] == "Nothing new."
    assert any(
        "none_reason is required" in error
        for error in validate_report({"candidates": [], "used": []}).errors
    )


def test_report_accepts_three_candidates_and_used_verdicts() -> None:
    candidate = {
        "kind": "gotcha",
        "scopes": ["api"],
        "title": "A gotcha",
        "summary": "Watch this.",
        "evidence": ["src/x.py:4-6"],
    }
    result = validate_report(
        {
            "candidates": [candidate, candidate, candidate],
            "used": [
                {"id": "entry-1", "verdict": "held"},
                {"id": "entry-2", "verdict": "wrong"},
                {"id": "entry-3", "verdict": "outdated"},
            ],
        }
    )
    assert result.ok
    assert result.report is not None
    assert result.report.none_reason is None
    assert result.report.candidates[0].evidence[0].start_line == 4
    assert result.report.as_dict()["used"][1]["verdict"] == "wrong"


def test_report_rejects_too_many_candidates_and_bad_used_rows() -> None:
    candidate = {
        "kind": "gotcha",
        "scopes": ["api"],
        "title": "A gotcha",
        "summary": "Watch this.",
        "evidence": ["src/x.py"],
    }
    assert any(
        "at most 3" in error
        for error in validate_report({"candidates": [candidate] * 4, "used": []}).errors
    )
    assert any(
        "none_reason must be null" in error
        for error in validate_report(
            {"candidates": [candidate], "none_reason": "extra", "used": []}
        ).errors
    )
    assert any(
        "verdict" in error
        for error in validate_report(
            {"candidates": [], "none_reason": "no", "used": [{"id": "e-1", "verdict": "maybe"}]}
        ).errors
    )
    assert any(
        "repeats" in error
        for error in validate_report(
            {
                "candidates": [],
                "none_reason": "no",
                "used": [
                    {"id": "e-1", "verdict": "held"},
                    {"id": "e-1", "verdict": "wrong"},
                ],
            }
        ).errors
    )
    assert validate_report([]).errors == ("report must be an object",)  # type: ignore[arg-type]
    bad_reason = validate_report({"candidates": [], "none_reason": "a\nb", "used": []})
    assert any("single line" in error for error in bad_reason.errors)


def test_entry_may_name_the_entry_it_replaces() -> None:
    result = validate_entry(_entry(id="gotcha-v2", supersedes="gotcha-v1"))
    assert result.ok
    assert result.entry is not None
    assert result.entry.as_dict()["supersedes"] == "gotcha-v1"
    assert any(
        "different entry" in error
        for error in validate_entry(_entry(id="gotcha-v1", supersedes="gotcha-v1")).errors
    )


def test_status_event_is_an_appended_line() -> None:
    result = validate_status_event(
        {
            "type": "status",
            "id": "gotcha-v1",
            "status": "needs_review",
            "at": "2026-12-12T06:12:00Z",
            "by": "ap-context",
            "reason": "Cited lines changed.",
        }
    )
    assert result.ok
    assert result.event is not None
    assert result.event.as_dict()["type"] == "status"
    bad = validate_status_event({"type": "edit", "id": "a"})
    assert any("type" in error for error in bad.errors)
    assert validate_status_event([]).errors == (  # type: ignore[arg-type]
        "status event must be an object",
    )
