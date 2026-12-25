"""What may be attached to a task."""

from __future__ import annotations

import pytest

from agentplane.domain.attachments import MAX_BYTES, check_file, check_link, file_kind


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("../notes.md", b"x"),
        ("a/notes.md", b"x"),
        (".env", b"x"),
        ("page.html", b"x"),
        ("notes", b"x"),
        ("big.pdf", b"x" * (MAX_BYTES + 1)),
        ("key.txt", b"-----BEGIN OPENSSH PRIVATE KEY-----"),
        ("aws.json", b'{"id": "AKIAABCDEFGHIJKLMNOP"}'),
    ],
)
def test_a_file_that_may_not_be_attached_is_refused(name: str, data: bytes) -> None:
    with pytest.raises(ValueError):
        check_file(name, data)


def test_plain_files_pass_and_pictures_are_not_scanned() -> None:
    check_file("notes.md", b"a note")
    check_file("shot.png", b"-----BEGIN PRIVATE KEY-----")
    assert file_kind("A.PNG") == "image"
    assert file_kind("r.pdf") == "other"


@pytest.mark.parametrize(
    ("url", "title"),
    [("javascript:alert(1)", "x"), ("https://a b", "x"), ("https://example.com", " ")],
)
def test_a_bad_link_is_refused(url: str, title: str) -> None:
    with pytest.raises(ValueError):
        check_link(url, title)
