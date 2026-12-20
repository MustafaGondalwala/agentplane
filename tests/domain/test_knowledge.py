"""Knowledge helpers and the entry and report validators (domain/knowledge.py)."""

from __future__ import annotations

import pytest

from agentplane.domain.knowledge import (
    CHANNEL,
    SUMMARY_MAX,
    KnowledgeError,
    automatic_candidate,
    closing_report,
    evidence_line_hash,
    fold_jsonl,
    match_contract,
    parse_lesson,
    parse_line_ref,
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


def test_closing_report_modes() -> None:
    report, warn = closing_report(
        {"candidates": [], "none_reason": "Nothing new.", "used": []}, require="on"
    )
    assert report is not None and warn is None
    with pytest.raises(ValueError, match="knowledge report required"):
        closing_report(None, require="on")
    report, warn = closing_report(None, require="warn")
    assert report is None and warn is not None
    assert closing_report(None, require="off") == (None, None)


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


def test_evidence_hash_changes_when_a_cited_line_changes() -> None:
    original = "alpha\nbeta\ngamma\n"
    edited = "alpha\nBETA\ngamma\n"
    assert evidence_line_hash(original, 2, 2) != evidence_line_hash(edited, 2, 2)
    assert evidence_line_hash(original, 1, 1) == evidence_line_hash("alpha\n", 1, 1)
    try:
        evidence_line_hash(original, 1, 9)
    except KnowledgeError as exc:
        assert "outside" in str(exc)
    else:
        raise AssertionError("expected KnowledgeError")


def test_fold_applies_a_status_event_and_keeps_unknown_keys_out_of_the_index_id() -> None:
    body = "\n".join(
        [
            '{"id":"old","kind":"gotcha","status":"active","scope":["api"],"extra":1}',
            '{"id":"new","kind":"gotcha","status":"active","scopes":["api"],"supersedes":"old"}',
            '{"type":"status","id":"old","status":"superseded","at":"2026-12-12T00:00:00Z","by":"ap-context","reason":"replaced"}',
        ]
    )
    folded = fold_jsonl(body)
    by_id = {item.record_id: item for item in folded}
    assert by_id["old"].status == "superseded"
    assert by_id["old"].scopes == ("api",)
    assert by_id["new"].status == "active"
    try:
        fold_jsonl('{"id":"a","status":"active"}\n{"id":"a","status":"active"}\n')
    except KnowledgeError as exc:
        assert "repeated" in str(exc)
    else:
        raise AssertionError("expected KnowledgeError")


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


def test_automatic_candidate_clips_and_keeps_only_file_evidence() -> None:
    body = automatic_candidate(
        kind_hint="surprise",
        title="Two\nlines",
        summary="x" * 700,
        evidence=["tkt_b91e3f608d", "../out.py", "/etc/hosts", "src/a.py:main:9-3", 7],
    )
    assert body is not None
    assert (body["kind"], body["title"], len(body["summary"])) == ("gotcha", "Two lines", 600)
    assert body["evidence"] == [{"path": "src/a.py"}]
    assert automatic_candidate(kind_hint="decision", title="t", summary=" ", evidence=[]) is None


def test_a_placeholder_none_reason_is_refused_with_the_placeholder_named() -> None:
    result = validate_report({"candidates": [], "none_reason": "<reason>", "used": []})

    assert any("placeholder <reason>" in error for error in result.errors)
    assert (
        validate_report(
            {"candidates": [], "none_reason": "Nothing new in this change.", "used": []}
        ).errors
        == ()
    )


def test_a_placeholder_candidate_title_or_summary_is_refused() -> None:
    candidate = {
        "kind": "gotcha",
        "scopes": ["api"],
        "title": "<short title>",
        "summary": "<what to do and why>",
        "evidence": ["src/x.py"],
    }
    errors = validate_report({"candidates": [candidate], "used": []}).errors

    assert any("title is still the placeholder <short title>" in error for error in errors)
    assert any("summary is still the placeholder <what to do and why>" in error for error in errors)


def test_a_lesson_splits_into_title_and_summary() -> None:
    title, summary = parse_lesson("  WHEN you add a guard\nDO try the bypass BECAUSE QA will ")
    assert title == "WHEN you add a guard DO try the bypass"
    assert summary == "BECAUSE QA will"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "do it",
        "WHEN x DO y",
        "WHEN x BECAUSE z",
        f"WHEN x DO {'y' * 200} BECAUSE z",
        "WHEN <what> DO <what> BECAUSE <why>",
        "WHEN you add a guard DO <what> BECAUSE <why>",
        "WHEN you add a guard DO try it BECAUSE <why>",
        "WHEN <what you meet> DO try it BECAUSE y",
        "WHEN x DO rename <what> to y BECAUSE z",
        "WHEN x DO y BECAUSE \ud800",
    ],
)
def test_a_lesson_without_its_parts_is_refused(text: str) -> None:
    with pytest.raises(KnowledgeError):
        parse_lesson(text)


def test_a_line_reference_names_a_file_and_lines() -> None:
    assert parse_line_ref("src/a.py:3") == ("src/a.py", 3, 3)
    assert parse_line_ref("./src/a.py:3-5") == ("src/a.py", 3, 5)


@pytest.mark.parametrize("ref", ["src/a.py", "src/a.py:0", "src/a.py:5-3", "../x:1", "/etc/x:1"])
def test_a_bad_line_reference_is_refused(ref: str) -> None:
    with pytest.raises(KnowledgeError):
        parse_line_ref(ref)


def test_a_lesson_may_name_a_placeholder_inside_a_part() -> None:
    title, _ = parse_lesson("WHEN you run git show <sha> DO quote it BECAUSE the shell reads <")
    assert title == "WHEN you run git show <sha> DO quote it"


def test_a_report_may_list_what_is_still_open() -> None:
    base: dict[str, object] = {"candidates": [], "none_reason": "nothing new", "used": []}

    without = validate_report(base)
    listed = validate_report({**base, "open": [" Wire the CLI "]})

    assert without.report is not None
    assert "open" not in without.report.as_dict()
    assert listed.report is not None
    assert listed.report.as_dict()["open"] == ["Wire the CLI"]


@pytest.mark.parametrize(
    "value",
    [
        "text",
        ["x"] * 11,
        [""],
        ["two\nlines"],
        ["<what is left>"],
        ["x" * 601],
        [3],
        ["cut \ud800"],
    ],
)
def test_a_bad_open_list_is_refused(value: object) -> None:
    checked = validate_report(
        {"candidates": [], "none_reason": "nothing new", "used": [], "open": value}
    )

    assert not checked.ok
    assert any(error.startswith("open") for error in checked.errors)
