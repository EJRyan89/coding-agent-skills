"""Regression tests for the one reader of a GitHub repository from a git remote's URL."""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import github_remote
from github_remote import github_repository


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/owner/repo.git", "owner/repo"),
        ("https://github.com/owner/repo", "owner/repo"),
        ("https://github.com/owner/repo/", "owner/repo"),
        ("http://github.com/owner/repo.git", "owner/repo"),
        ("https://user@github.com/Owner/my.repo.git", "Owner/my.repo"),
        ("https://GitHub.com/owner/repo", "owner/repo"),
        ("git@github.com:owner/repo.git", "owner/repo"),
        ("git@github.com:owner/repo", "owner/repo"),
        ("ssh://git@github.com/owner/repo.git", "owner/repo"),
        ("ssh://git@github.com:22/owner/repo", "owner/repo"),
        pytest.param("  https://github.com/owner/repo.git\n", "owner/repo", id="padded-with-spaces-and-a-newline"),
    ],
)
def test_each_github_com_form_names_its_repository_as_written(url: str, expected: str) -> None:
    assert expected == github_repository(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.invalid/github.com/owner/repo",
        "https://example.invalid/mirror/github.com:owner/repo.git",
        "git@example.invalid:github.com/owner/repo",
        "ssh://git@example.invalid/github.com/owner/repo.git",
        "https://github.com.example.invalid/owner/repo",
        "https://github.com@example.invalid/owner/repo",
        "https://example.invalid#@github.com/owner/repo.git",
        "https://example.invalid?@github.com/owner/repo",
        "https://user@example.invalid#@github.com/owner/repo",
        "https://example.invalid/?github.com/owner/repo",
        "https://gitlab.com/owner/repo.git",
        "https://github.com/owner/repo/extra",
        "https://github.com/owner",
        "github.com/owner/repo",
        "C:/remotes/repo.git",
        # Hosts of their own, which Unicode case folding reads as github.com: a dotless i and a dotted capital I.
        "https://g\u0131thub.com/owner/repo",
        "https://G\u0130THUB.com/owner/repo",
        "git@g\u0131thub.com:owner/repo.git",
        "ssh://git@g\u0131thub.com/owner/repo",
        # Names no GitHub repository has: a Kelvin sign and a long s.
        "https://github.com/\u212ade/repo",
        "https://github.com/owner/repo\u017f",
        pytest.param("", id="empty"),
    ],
)
def test_a_url_on_another_host_or_in_another_shape_is_refused(url: str) -> None:
    assert github_repository(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://example.invalid#@github.com/owner/repo.git",
        "https://example.invalid?@github.com/owner/repo",
        "http://example.invalid#x@github.com/owner/repo",
        "https://user@example.invalid?q=1@github.com/owner/repo/",
    ],
)
def test_a_userinfo_holding_a_fragment_or_query_mark_is_on_the_host_before_it_never_github_com(url: str) -> None:
    # git reads the host as urlsplit does: a `#` or `?` ends the authority, so what follows it is not the host.
    assert urlsplit(url).hostname != "github.com"
    assert github_repository(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/owner/repo.git",
        "https://user@github.com/owner/repo",
        "https://user:token@github.com/owner/repo",
        "ssh://git@github.com:22/owner/repo",
    ],
)
def test_each_accepted_url_is_on_github_com_as_urlsplit_reads_its_host(url: str) -> None:
    assert urlsplit(url).hostname == "github.com"
    assert github_repository(url) == "owner/repo"


def test_the_repository_characters_are_github_s_name_characters() -> None:
    # Pinned against an independent literal: every reader of an owner/name builds on this one class.
    assert github_remote.REPOSITORY_CHARACTERS == "A-Za-z0-9_.-"
    assert github_remote.OWNER_AND_NAME == "[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"


# The owner/name spellings a remote's URL names, as the reader read them before the class moved here: any run of the
# repository characters on each side of one `/`, a `.git` it ends with left off, and nothing else.
@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("o/r", "o/r"),
        ("O-1/r.2", "O-1/r.2"),
        ("o_/_r", "o_/_r"),
        (".github/.github", ".github/.github"),
        ("o/.", "o/."),
        ("o/..", "o/.."),
        ("-o/r-", "-o/r-"),
        ("o/r.git", "o/r"),
        ("a/b/c", None),
        ("o r/x", None),
        ("\u00f6/r", None),
        ("o/r!", None),
        ("/r", None),
        ("o/", None),
        ("o", None),
        ("o/r\u0661", None),
    ],
)
def test_each_owner_and_name_spelling_is_read_as_before(written: str, expected: str | None) -> None:
    assert github_repository(f"https://github.com/{written}") == expected
