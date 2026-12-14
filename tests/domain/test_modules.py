"""Module map parsing and path resolution (domain/modules.py)."""

from __future__ import annotations

import pytest

from agentplane.domain.modules import (
    ModuleMapError,
    parse_modules,
    path_matches,
    strip_line_suffix,
)


def test_missing_fields_take_origin_defaults() -> None:
    parsed = parse_modules("[modules.only]\n")
    module = parsed.modules[0]
    assert module.name == "only"
    assert module.title == "only"
    assert module.role == "coding"
    assert module.lead == ""
    assert module.summary == ""
    assert module.paths == ()
    assert module.docs == ()
    assert module.tests == ()
    assert module.entry == ()
    assert module.outputs == ()
    assert module.scopes == ()
    assert module.depends_on == ()
    assert parsed.get("only") is module
    assert parsed.get("missing") is None


def test_empty_document_is_an_empty_map() -> None:
    assert parse_modules("").modules == ()
    assert parse_modules("").resolve("src/a.py") == ()
    assert parse_modules("").primary("src/a.py") is None


def test_reads_every_field_and_keeps_source_order() -> None:
    text = """
[modules.cli]
title = "CLI"
role = "coding"
lead = "ap-core"
summary = "Command line"
paths = ["src/agentplane/cli/**"]
docs = ["docs/design/cli.md"]
tests = ["tests/cli/**"]
entry = ["agentplane --help"]
outputs = ["dist/**"]
scopes = ["cli"]
depends_on = ["domain"]

[modules.domain]
title = "Domain"
paths = ["src/agentplane/domain/**"]
"""
    parsed = parse_modules(text)
    assert [module.name for module in parsed.modules] == ["cli", "domain"]
    cli = parsed.get("cli")
    assert cli is not None
    assert cli.lead == "ap-core"
    assert cli.entry == ("agentplane --help",)
    assert cli.depends_on == ("domain",)


def test_list_fields_must_be_arrays_of_strings() -> None:
    with pytest.raises(ModuleMapError, match=r"core\.paths must be an array of strings"):
        parse_modules('[modules.core]\npaths = "src"\n')
    with pytest.raises(ModuleMapError, match="paths must be an array of strings"):
        parse_modules("[modules.core]\npaths = [1]\n")


def test_string_fields_reject_non_strings() -> None:
    with pytest.raises(ModuleMapError, match=r"core\.title must be a string"):
        parse_modules("[modules.core]\ntitle = 1\n")


def test_unknown_dependency_is_an_error() -> None:
    with pytest.raises(ModuleMapError, match="unknown module missing") as exc:
        parse_modules('[modules.core]\ndepends_on = ["missing"]\n')
    assert exc.value.errors


def test_invalid_toml_and_a_non_table_are_errors() -> None:
    with pytest.raises(ModuleMapError, match="not valid TOML"):
        parse_modules("modules = [\n")
    with pytest.raises(ModuleMapError, match="modules must be a table"):
        parse_modules("modules = 1\n")
    with pytest.raises(ModuleMapError, match="module must be a table"):
        parse_modules("modules = { core = 1 }\n")


def test_module_name_must_be_an_identifier() -> None:
    with pytest.raises(ModuleMapError, match="module name"):
        parse_modules('[modules."has space"]\ntitle = "x"\n')


def test_star_stays_in_one_segment_and_double_star_crosses() -> None:
    parsed = parse_modules(
        '[modules.flat]\npaths = ["src/*.py"]\n\n[modules.deep]\npaths = ["lib/**"]\n'
    )
    assert parsed.resolve("src/a.py") == ("flat",)
    assert parsed.resolve("src/pkg/a.py") == ()
    assert parsed.resolve("lib/a/b.py") == ("deep",)
    assert path_matches("scripts/bank_pipeline.py", "scripts/bank*.py")
    assert not path_matches("scripts/other.py", "scripts/bank*.py")


def test_token_and_directory_prefix_cover_children() -> None:
    parsed = parse_modules('[modules.films]\noutputs = ["films/<slug>"]\n')
    assert parsed.resolve("films/ch01/shot.json") == ("films",)
    assert parsed.resolve("films/ch01") == ("films",)


def test_resolve_lists_every_match_and_primary_picks_the_longest() -> None:
    text = """
[modules.wide]
paths = ["src/**"]

[modules.cli]
paths = ["src/agentplane/cli/**"]

[modules.same]
paths = ["src/agentplane/cli/**"]
"""
    parsed = parse_modules(text)
    path = "src/agentplane/cli/main.py"
    assert parsed.resolve(path) == ("wide", "cli", "same")
    assert parsed.primary(path) == "cli"
    assert parsed.primary("src/agentplane/domain/x.py") == "wide"
    assert parsed.primary("README.md") is None
    assert parsed.resolve("") == ()
    assert parsed.primary("./src/agentplane/domain/x.py") == "wide"


def test_equal_length_patterns_break_ties_by_source_order() -> None:
    text = """
[modules.a]
paths = ["src/x.py"]

[modules.b]
paths = ["src/x.py"]
"""
    parsed = parse_modules(text)
    assert parsed.resolve("src/x.py") == ("a", "b")
    assert parsed.primary("src/x.py") == "a"


def test_primary_of_an_empty_path_is_none() -> None:
    parsed = parse_modules('[modules.docs]\ndocs = ["docs"]\n')
    assert parsed.primary("") is None
    assert parsed.primary("   ") is None


def test_double_star_slash_question_mark_and_blank_patterns() -> None:
    assert path_matches("src/pkg/a.py", "src/**/*.py")
    assert path_matches("a.py", "**/*.py")
    assert path_matches("src/ax.py", "src/a?.py")
    assert not path_matches("src/abc.py", "src/a?.py")
    assert not path_matches("src/a.py", "")
    assert not path_matches("src/a.py", "/")


def test_bare_directory_pattern_covers_files_inside_it() -> None:
    parsed = parse_modules('[modules.docs]\ndocs = ["docs"]\n')
    assert parsed.resolve("docs/architecture.md") == ("docs",)
    assert parsed.primary("docs/architecture.md") == "docs"


def test_strip_line_suffix_removes_a_line_or_a_range_only() -> None:
    assert strip_line_suffix("src/agentplane/domain/gates.py:5") == "src/agentplane/domain/gates.py"
    assert strip_line_suffix("src/x.py:5-9") == "src/x.py"
    assert strip_line_suffix("src/x.py") == "src/x.py"
    assert strip_line_suffix(" src/x.py:12 ") == "src/x.py"
    assert strip_line_suffix("cnc_2c6fd05d18") == "cnc_2c6fd05d18"
