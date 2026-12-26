"""The web page of a linked pull request, worked out from where origin points."""

from __future__ import annotations

import pytest

from agentplane.domain.pulls import web_address

PAGE = "https://github.com/acme/app.site/pull/12"


@pytest.mark.parametrize(
    "remote",
    [
        "https://github.com/acme/app.site.git",
        "https://github.com/acme/app.site/",
        "https://someone:word@github.com/acme/app.site.git",
        "ssh://git@github.com/acme/app.site.git",
        "ssh://git@github.com:22/acme/app.site",
        "git@github.com:acme/app.site.git",
        "github.com:acme/app.site",
        "git@github.com:acme/app.site.git\n",
    ],
)
def test_a_github_remote_gives_the_page_of_the_pull_request(remote: str) -> None:
    assert web_address(remote, 12) == PAGE


@pytest.mark.parametrize(
    "remote",
    [
        "",
        "/srv/git/app.git",
        "../app.git",
        "https://gitlab.com/acme/app.git",
        "https://github.com.example.com/acme/app.git",
        "https://example.com/github.com/acme/app.git",
        "git@github.example.com:acme/app.git",
        "https://github.com/acme",
        "https://github.com/acme/app/extra",
        "https://github.com/acme/..",
        "git@github.com:acme/app git",
        "javascript:alert(1)",
    ],
)
def test_anything_else_gives_no_address(remote: str) -> None:
    assert web_address(remote, 12) is None
