"""Protected files: built-in patterns, the project's own list and the proposal."""

from __future__ import annotations

import pytest

from agentplane.domain.protected import (
    parse_protected_list,
    propose_protected,
    protected_reason,
)


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("AGENTS.md", "an agent or team rule file"),
        ("docs/CLAUDE.md", "an agent or team rule file"),
        (".claude/settings.json", "an agent or team rule file"),
        (".cursor/rules/style.mdc", "an agent or team rule file"),
        (".agentplane/modules.toml", "an agent or team rule file"),
        (".agentplane/scripts/merge.sh", "an agent or team rule file"),
        (".agentplane/merge_pr.sh", "an agent or team rule file"),
        (".agentplane/run_gates.sh", "an agent or team rule file"),
        (".github/workflows/ci.yml", "a CI or release file"),
        (".circleci/config.yml", "a CI or release file"),
        (".gitlab-ci.yml", "a CI or release file"),
        ("Jenkinsfile", "a CI or release file"),
        ("scripts/release.py", "a CI or release file"),
        ("deploy/prod.yaml", "a CI or release file"),
        (".env.local", "a secrets or key file"),
        ("certs/server.pem", "a secrets or key file"),
        ("private.key", "a secrets or key file"),
        ("id_rsa", "a secrets or key file"),
        ("config/secrets.yml", "a secrets or key file"),
        ("credentials.json", "a secrets or key file"),
        ("db/migrations/0001.py", "a database migration or schema"),
        ("src/app/storage/migrations.py", "a database migration or schema"),
        ("db/schema.rb", "a database migration or schema"),
        ("queries/report.sql", "a database migration or schema"),
        ("tests/fixtures/seed.sql", "a database migration or schema"),
        ("terraform/main.tf", "an infrastructure file"),
        ("k8s/app.yaml", "an infrastructure file"),
        ("helm/values.yaml", "an infrastructure file"),
        ("docker-compose.yml", "an infrastructure file"),
        ("Dockerfile", "an infrastructure file"),
        ("api.Dockerfile", "an infrastructure file"),
        ("build/Web.DOCKERFILE", "an infrastructure file"),
        ("ui/package.json", "a dependency or build file"),
        ("uv.lock", "a dependency or build file"),
        ("Cargo.lock", "a dependency or build file"),
        ("flake.lock", "a dependency or build file"),
        ("go.sum", "a dependency or build file"),
        ("Pipfile.lock", "a dependency or build file"),
        ("composer.lock", "a dependency or build file"),
        ("bun.lockb", "a dependency or build file"),
        (".agentplane/check.py", "an agent or team rule file"),
        ("requirements-dev.txt", "a dependency or build file"),
        ("Makefile", "a dependency or build file"),
        (".gitignore", "a git ignore file"),
        ("src/app/auth.py", "login or permission code"),
        ("src/app/services/permission.py", "login or permission code"),
        ("./src/app/Security/check.ts", "login or permission code"),
    ],
)
def test_each_built_in_group_protects_its_files(path: str, reason: str) -> None:
    assert protected_reason(path) == reason


@pytest.mark.parametrize(
    "path",
    [
        "src/app/cart.py",
        "docs/guide/init.md",
        "changes/task_1.md",
        ".agentplane/knowledge/entries.jsonl",
        ".agentplane/artifacts/plan.md",
        ".agentplane/artifacts/check.sh",
        ".agentplane/knowledge/entries.json",
        "docs/release-notes.md",
        "",
    ],
)
def test_an_ordinary_file_is_not_protected(path: str) -> None:
    assert protected_reason(path) is None


@pytest.mark.parametrize(
    "path",
    [
        "tests/services/test_home_permission.py",
        "ui/src/pages/Auth.test.tsx",
        "pkg/security_test.go",
        "tests/storage/test_migrations.py",
    ],
)
def test_name_matches_leave_test_files_alone(path: str) -> None:
    assert protected_reason(path) is None


@pytest.mark.parametrize(
    "path",
    ["src/roles/rules.py", "src/flow/gate.py", "src/flow/deep/step.py", "app/hosts.py"],
)
def test_the_project_list_protects_files_folders_and_globs(path: str) -> None:
    extra = ("src/roles", "src/flow/**", "app/host?.py")

    assert protected_reason(path) is None
    assert protected_reason(path, extra) == "a file on this project's protected list"


def test_a_list_is_read_from_commas_and_lines() -> None:
    assert parse_protected_list(" ./src/a.py, src/b/**\n\nsrc/a.py,docs/ ") == (
        "src/a.py",
        "src/b/**",
        "docs",
    )
    assert parse_protected_list("") == ()


@pytest.mark.parametrize("value", ["/etc/passwd", "~/x", "../x", "a/../b", "C:/x", "a\x1bb", "."])
def test_a_path_outside_the_repository_is_refused(value: str) -> None:
    with pytest.raises(ValueError, match="inside the repository"):
        parse_protected_list(value)


def test_the_proposal_names_files_that_may_decide_rights() -> None:
    assert propose_protected(
        [
            "src/app/services/roles.py",
            "src/app/domain/gates.py",
            "src/app/access_policy.ts",
            "src/app/cart.py",
            "src/app/auth.py",
            "tests/test_roles.py",
            "docs/roles.md",
            "Makefile",
        ]
    ) == ["src/app/access_policy.ts", "src/app/domain/gates.py", "src/app/services/roles.py"]
