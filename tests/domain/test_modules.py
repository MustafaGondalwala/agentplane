"""Module map parsing and path resolution (domain/modules.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.domain.modules import (
    ModuleMapError,
    parse_modules,
    path_matches,
    strip_line_suffix,
)
from agentplane.domain.scan import ModuleProposal
from agentplane.services.scan import render_modules_toml

_REPO = Path(__file__).resolve().parents[2]
_PROFILE_KEYS = ("test_commands", "test_one", "test_names", "test_fakes", "test_env")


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


def test_the_testing_profile_is_read_as_written() -> None:
    parsed = parse_modules("""
[modules.gateway]
paths = ["gateway"]
tests = ["gateway/__tests__"]
test_commands = ["npm test", "npm run test:e2e"]
test_one = "node_modules/.bin/jest {file}"
test_names = ["*.test.js"]
test_fakes = ["gateway/__tests__/__mocks__"]
test_env = ["DATABASE_URL=fake://db"]
""")
    module = parsed.modules[0]
    assert module.test_commands == ("npm test", "npm run test:e2e")
    assert module.test_one == "node_modules/.bin/jest {file}"
    assert module.test_names == ("*.test.js",)
    assert module.test_fakes == ("gateway/__tests__/__mocks__",)
    assert module.test_env == ("DATABASE_URL=fake://db",)
    assert parsed.warnings == ()


def test_a_module_without_a_testing_profile_is_as_before() -> None:
    parsed = parse_modules('[modules.core]\npaths = ["src"]\ntests = ["tests"]\n')
    module = parsed.modules[0]
    assert (module.test_commands, module.test_one, module.test_names) == ((), "", ())
    assert (module.test_fakes, module.test_env) == ((), ())
    assert module.match_patterns == ("src", "tests")
    assert parsed.warnings == ()


def test_shared_fakes_and_name_patterns_do_not_decide_who_owns_a_path() -> None:
    parsed = parse_modules(
        '[modules.core]\npaths = ["src"]\ntest_fakes = ["fakes"]\ntest_names = ["*.spec"]\n'
    )
    assert parsed.resolve("fakes/db.py") == ()
    assert parsed.resolve("a.spec") == ()


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ('test_commands = "npm test"', "core.test_commands must be an array of strings"),
        ("test_commands = [1]", "core.test_commands must be an array of strings"),
        ('test_names = "*.py"', "core.test_names must be an array of strings"),
        ("test_fakes = [2]", "core.test_fakes must be an array of strings"),
        ('test_env = { A = "1" }', "core.test_env must be an array of strings"),
        ('test_one = ["run {file}"]', "core.test_one must be a string"),
        ('test_one = "pytest"', "core.test_one must hold {file}"),
        ('test_one = ""', "core.test_one must hold {file}"),
        ('test_commands = ["  "]', "core.test_commands entry 1 must not be blank"),
        ('test_env = [""]', "core.test_env entry 1 must not be blank"),
        ('test_fakes = ["ok", "../up"]', "core.test_fakes entry 2 must stay inside"),
        ('test_fakes = ["/etc/fakes"]', "core.test_fakes entry 1 must stay inside"),
        ('test_fakes = ["~/fakes"]', "core.test_fakes entry 1 must stay inside"),
        ('test_fakes = ["C:/fakes"]', "core.test_fakes entry 1 must stay inside"),
        ("test_fakes = ['..\\up']", "core.test_fakes entry 1 must stay inside"),
        ('test_fakes = [" /etc"]', "core.test_fakes entry 1 must stay inside"),
        ('test_names = ["a/../../*.py"]', "core.test_names entry 1 must stay inside"),
    ],
)
def test_a_bad_profile_value_is_refused_and_names_the_key(line: str, message: str) -> None:
    with pytest.raises(ModuleMapError) as exc:
        parse_modules(f"[modules.core]\n{line}\n")
    assert message in str(exc.value)


@pytest.mark.parametrize("entry", ["s3cret", "=s3cret", "1A=s3cret", "A B=s3cret", " A=s3cret"])
def test_a_bad_setting_is_refused_without_repeating_it(entry: str) -> None:
    with pytest.raises(ModuleMapError) as exc:
        parse_modules(f'[modules.core]\ntest_env = ["{entry}"]\n')
    assert "core.test_env entry 1 must be NAME=value" in str(exc.value)
    assert "s3cret" not in str(exc.value)


def test_every_problem_of_a_profile_is_listed() -> None:
    with pytest.raises(ModuleMapError) as exc:
        parse_modules('[modules.core]\ntest_one = "x"\ntest_env = ["x"]\ntest_fakes = ["/x"]\n')
    assert len(exc.value.errors) == 3


def test_unusual_values_that_are_fine() -> None:
    module = parse_modules(
        '[modules.core]\ntest_fakes = ["**/__mocks__", "a..b/x"]\ntest_env = ["EMPTY=", "U=a=b"]\n'
    ).modules[0]
    assert module.test_fakes == ("**/__mocks__", "a..b/x")
    assert module.test_env == ("EMPTY=", "U=a=b")


def test_an_unknown_key_warns_and_is_not_refused() -> None:
    parsed = parse_modules('[modules.core]\npaths = ["src"]\ntest_command = "pytest"\n')
    assert parsed.modules[0].paths == ("src",)
    (warning,) = parsed.warnings
    assert warning.startswith("core: unknown key 'test_command' ignored; known keys: ")
    for key in (*_PROFILE_KEYS, "paths", "depends_on", "title"):
        assert key in warning


def test_unknown_keys_of_a_module_share_one_line() -> None:
    parsed = parse_modules('[modules.core]\n"bad\\nkey" = 1\n[modules.core.try]\nrun = "x"\n')
    (warning,) = parsed.warnings
    assert "unknown keys 'bad\\nkey', 'try' ignored" in warning
    assert "\n" not in warning


def test_the_map_of_this_repository_gives_no_warning() -> None:
    text = (_REPO / ".agentplane" / "modules.toml").read_text(encoding="utf-8")
    assert parse_modules(text).warnings == ()


def test_a_map_written_by_scan_gives_no_warning() -> None:
    proposal = ModuleProposal(name="core", title="Core", lead="ada", summary="s", paths=("src",))
    assert parse_modules(render_modules_toml([proposal])).warnings == ()
