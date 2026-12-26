"""Regression tests for the one reader of a GitHub repository from a git remote's URL."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import github_remote
from git_client import GitClient, GitError, GitResult
from github_remote import Remote, SeveralUrls, github_repository, remote_repository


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


FIRST = "https://github.com/first/repo"
SECOND = "https://github.com/second/repo"


def git(checkout: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(checkout), *arguments], check=True, capture_output=True)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    return tmp_path


@pytest.mark.parametrize(
    ("configured", "settings", "repository"),
    [
        pytest.param(FIRST, {}, "first/repo", id="no-rewrite"),
        # The repository git fetches from, never the one the configured URL alone names.
        pytest.param(FIRST, {f"url.{SECOND}.insteadOf": FIRST}, "second/repo", id="one-repository-to-another"),
        pytest.param("gh:first/repo", {"url.git@github.com:.insteadOf": "gh:"}, "first/repo", id="an-alias"),
        # A mirror or a path names no repository on GitHub, so the configured URL says which one it stands for.
        pytest.param(
            FIRST, {"url.https://mirror.invalid/.insteadOf": "https://github.com/"}, "first/repo", id="mirror"
        ),
        pytest.param(FIRST, {"url./srv/mirror/.insteadOf": "https://github.com/"}, "first/repo", id="local-mirror"),
        pytest.param("https://gitlab.invalid/o/r", {}, None, id="another-host"),
        # Where a push goes is not where git fetches from, so neither setting of it is read.
        pytest.param(FIRST, {f"url.{SECOND}.pushInsteadOf": FIRST}, "first/repo", id="a-push-rewrite"),
        pytest.param(FIRST, {"remote.origin.pushurl": SECOND}, "first/repo", id="a-push-url"),
    ],
)
def test_a_remote_names_the_repository_git_fetches_from_and_else_the_configured_one(
    checkout: Path, configured: str, settings: dict[str, str], repository: str | None
) -> None:
    git(checkout, "remote", "add", "origin", configured)
    for name, value in settings.items():
        git(checkout, "config", name, value)
    assert remote_repository(GitClient(), checkout) == Remote(configured, repository)


def test_another_remote_is_read_by_its_own_name(checkout: Path) -> None:
    git(checkout, "remote", "add", "origin", FIRST)
    git(checkout, "remote", "add", "upstream", SECOND)
    assert remote_repository(GitClient(), checkout, "upstream") == Remote(SECOND, "second/repo")


def test_a_remote_with_no_url_names_nothing(checkout: Path) -> None:
    assert remote_repository(GitClient(), checkout) == Remote(None, None)


@pytest.mark.parametrize("second", [SECOND, FIRST, "", "https://github.com/second/re\npo"])
def test_a_remote_with_more_than_one_url_is_refused_whatever_the_second_names(checkout: Path, second: str) -> None:
    # git fetches from the first URL, an empty one resetting the list, while `config --get` answers the last.
    git(checkout, "remote", "add", "origin", FIRST)
    git(checkout, "config", "--add", "remote.origin.url", second)
    with pytest.raises(SeveralUrls, match=r"^origin has more than one URL, https://github\.com/first/repo and "):
        remote_repository(GitClient(), checkout)


def test_a_configuration_git_cannot_read_is_git_s_failure_never_a_remote_with_no_url(checkout: Path) -> None:
    (checkout / ".git" / "config").write_text("[broken\n", encoding="utf-8")
    with pytest.raises(GitError, match="bad config line 1"):
        remote_repository(GitClient(), checkout)


def test_a_fetch_url_git_cannot_answer_is_git_s_failure_never_the_configured_url(checkout: Path) -> None:
    def answer(command: Sequence[str], timeout: float) -> GitResult:
        if "get-url" in command:
            return GitResult(2, "", "error: No such remote 'origin'\n")
        return GitResult(0, f"{FIRST}\0", "")

    with pytest.raises(GitError, match="No such remote"):
        remote_repository(GitClient(answer), checkout)
