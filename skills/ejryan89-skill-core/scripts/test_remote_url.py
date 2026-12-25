"""Regression tests for the one redaction of a git remote's URL, and of a setting's name that holds one, for a message
that prints it, and for the one sentence that refuses a remote with more than one URL."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from flat_text import flat_text
from remote_url import redacted, redacted_key, setting_step, several_urls

PLANTED = "SECRETTOK"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # userinfo in every scheme git reaches a remote by, whatever it holds.
        ("https://user:SECRETTOK@github.com/o/r", "https://<credentials>@github.com/o/r"),
        ("http://user:SECRETTOK@host/o/r.git", "http://<credentials>@host/o/r.git"),
        ("https://SECRETTOK@github.com/o/r", "https://<credentials>@github.com/o/r"),
        ("https://user@github.com/o/r", "https://<credentials>@github.com/o/r"),
        ("https://x-access-token:SECRETTOK@github.com/o/r.git", "https://<credentials>@github.com/o/r.git"),
        ("ssh://git:SECRETTOK@host:22/o/r", "ssh://<credentials>@host:22/o/r"),
        ("git+ssh://user:SECRETTOK@host/o/r", "git+ssh://<credentials>@host/o/r"),
        ("ssh+git://user:SECRETTOK@host/o/r", "ssh+git://<credentials>@host/o/r"),
        ("ftps://user:SECRETTOK@host/o/r", "ftps://<credentials>@host/o/r"),
        ("HTTPS://user:SECRETTOK@GitHub.com/o/r", "HTTPS://<credentials>@GitHub.com/o/r"),
        ("file://user:SECRETTOK@host/srv/r", "file://<credentials>@host/srv/r"),
        # A remote helper's <transport>:: before the address.
        ("persistent-https::https://user:SECRETTOK@host/x", "persistent-https::https://<credentials>@host/x"),
        # Extra slashes before the userinfo, which git's HTTP transport skips, sending the credentials to the host.
        ("https:///user:SECRETTOK@host/o/r", "https://<credentials>@host/o/r"),
        ("HTTP:///SECRETTOK@host/o/r", "HTTP://<credentials>@host/o/r"),
        ("https:/user:SECRETTOK@host/o/r", "<credentials>@host/o/r"),
        # No path after the host.
        ("https://user:SECRETTOK@host", "https://<credentials>@host"),
        # A password holding a raw character that ends an authority, or a second @: the last @ ends the userinfo.
        ("https://user:SEC@RETTOK@host/o/r", "https://<credentials>@host/o/r"),
        ("https://user:SEC/RETTOK@host/o/r", "https://<credentials>@host/o/r"),
        # A ? or # before the last @ may start a query that holds the @, or be a password's own, so nothing is kept.
        ("https://user:SEC?RETTOK@host/o/r", "https://<redacted>"),
        ("https://user:SEC#RETTOK@host/o/r", "https://<redacted>"),
        ("https://host/o/r?email=a@b&token=SECRETTOK", "https://<redacted>"),
        ("https://u:SECRETTOK@host/o/r#a@b?token=SECRETTOK", "https://<redacted>"),
        # A line break or a control character inside the userinfo is gone with it, before any flattening.
        ("https://user:SEC\nRETTOK@host/o/r", "https://<credentials>@host/o/r"),
        ("https://user:SEC\x1b[2JRETTOK@host/o/r", "https://<credentials>@host/o/r"),
        # A query and a fragment, in the URL form.
        ("https://host/o/r.git?access_token=SECRETTOK", "https://host/o/r.git?<redacted>"),
        ("https://host/o/r#SECRETTOK", "https://host/o/r#<redacted>"),
        ("https://host/o/r?a=SECRETTOK#SECRETTOK", "https://host/o/r?<redacted>#<redacted>"),
        ("https://host/o/r#frag?SECRETTOK", "https://host/o/r#<redacted>"),
        ("https://u:SECRETTOK@host/o/r?t=SECRETTOK", "https://<credentials>@host/o/r?<redacted>"),
        # The scp-like form, whose user may itself be a token, and whose ? is its path's own.
        ("git@github.com:o/r.git", "<credentials>@github.com:o/r.git"),
        ("SECRETTOK@host:o/r", "<credentials>@host:o/r"),
        ("user:SECRETTOK@host:o/r", "<credentials>@host:o/r"),
        ("git@host:o/r?SECRETTOK", "<credentials>@host:o/r?SECRETTOK"),
        # Leading whitespace keeps the URL form.
        ("  https://user:SECRETTOK@host/o/r", "  https://<credentials>@host/o/r"),
    ],
)
def test_each_form_s_credentials_are_redacted(url: str, expected: str) -> None:
    assert redacted(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/owner/repo",
        "https://github.com/owner/repo.git",
        "ssh://host:22/o/r",
        "github.com:o/r",
        "/srv/repo.git",
        "/srv/a@b/repo",
        "/srv/repo?x#y",
        "file:///srv/repo",
        "file:///srv/a@b/repo",
        "FILE:///srv/a@b/repo",
        "../repo",
        "",
    ],
)
def test_a_url_or_path_with_nothing_to_redact_is_printed_as_it_is(url: str) -> None:
    assert redacted(url) == url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # Text before an @ that is no userinfo is lost, never a secret kept.
        ("https://host/o/r@v", "https://<credentials>@v"),
        ("C:\\a@b\\repo", "<credentials>@b\\repo"),
        ("./a@b/repo", "<credentials>@b/repo"),
        ("https://host?x@y/r", "https://<redacted>"),
        # A raw ? in a URL's path starts what is printed as its query.
        ("https://host/o/what?/r", "https://host/o/what?<redacted>"),
    ],
)
def test_the_redaction_only_ever_removes_too_much(url: str, expected: str) -> None:
    assert redacted(url) == expected


def test_a_redacted_url_flattened_after_holds_no_part_of_a_secret_split_by_a_line_break() -> None:
    url = "https://user:SEC\nRETTOK@host/o/r"
    assert flat_text(redacted(url)) == "https://<credentials>@host/o/r"
    assert "RETTOK" not in flat_text(redacted(url))
    # Flattened first, the userinfo would be judged after its line break became a space; redacting first is the order.
    assert PLANTED not in redacted(url)


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        # A URL in the subsection, whatever the section, up to the variable after its last dot.
        ("url.https://SECRETTOK@github.com/.insteadof", "url.https://<credentials>@github.com/.insteadof"),
        ("url.https://u:SECRETTOK@github.com/.pushinsteadof", "url.https://<credentials>@github.com/.pushinsteadof"),
        ("http.https://SECRETTOK@h.example/.extraheader", "http.https://<credentials>@h.example/.extraheader"),
        ("http.https://h.example/o?t=SECRETTOK.proxy", "http.https://h.example/o?<redacted>.proxy"),
        ("credential.https://u:SECRETTOK@h.example.helper", "credential.https://<credentials>@h.example.helper"),
        ("lfs.https://SECRETTOK@h/o/r.git/info/lfs.access", "lfs.https://<credentials>@h/o/r.git/info/lfs.access"),
        # A URL that stands after other text in the subsection.
        (
            "includeif.hasconfig:remote.*.url:https://SECRETTOK@h/**.path",
            "includeif.hasconfig:remote.*.url:https://<credentials>@h/**.path",
        ),
        # A URL with no scheme, in the sections whose subsection git reads as one.
        ("credential.SECRETTOK@h.example.helper", "credential.<credentials>@h.example.helper"),
        ("credential.u:SECRETTOK@h.example.helper", "credential.<credentials>@h.example.helper"),
        ("url.SECRETTOK@github.com:.insteadof", "url.<credentials>@github.com:.insteadof"),
        ("URL.SECRETTOK@github.com:.insteadOf", "URL.<credentials>@github.com:.insteadOf"),
    ],
)
def test_a_url_that_keys_a_setting_is_redacted_in_the_setting_s_name(key: str, expected: str) -> None:
    assert redacted_key(key) == expected
    assert PLANTED not in expected


@pytest.mark.parametrize(
    "key",
    [
        "core.hookspath",
        "http.sslverify",
        "http.https://*.example.com/.proxy",
        "credential.h.example.helper",
        "url./srv/a@b/.insteadof",
        # A name or a path holding an @, which is no URL.
        "remote.me@work.url",
        "branch.me@topic.merge",
        "includeif.gitdir:/srv/a@b/.path",
        "includeif.onbranch:me@topic.path",
        "nodot",
        "",
    ],
)
def test_a_setting_s_name_with_no_url_to_redact_is_printed_as_it_is(key: str) -> None:
    assert redacted_key(key) == key


def test_a_remote_with_several_urls_is_refused_with_each_redacted_on_one_line_and_the_command_that_keeps_one() -> None:
    assert several_urls("origin", ["https://user:SECRETTOK@host/o/r", "https://host/o/re\npo", ""]) == (
        "origin has more than one URL, https://<credentials>@host/o/r and https://host/o/re po and , so which "
        "repository it names cannot be told; keep one with git config --replace-all remote.origin.url <url>"
    )


# A remote's or a branch's name git takes, and the setting it keys as a refusal shows it, where a shell reads the name
# as more than text: Bash the first two, and PowerShell the third, since it ends a quoted string at a curly quote too.
# The last two split or reorder the line that prints them.
UNSAFE_NAMES = [
    ("a;b", "remote.a;b.url"),
    ("a$(id)", "remote.a$(id).url"),
    ("x\u2019;calc;\u2019", "remote.x\u2019;calc;\u2019.url"),
    ("a\u2028READY", "remote.a READY.url"),
    ("a\u202eb", "remote.a\\u202eb.url"),
]


@pytest.mark.parametrize(("remote", "shown"), UNSAFE_NAMES)
def test_a_remote_s_name_a_shell_may_read_otherwise_is_in_no_command(remote: str, shown: str) -> None:
    named = shown.removeprefix("remote.").removesuffix(".url")
    assert several_urls(remote, ["one", "two"]) == (
        f"{named} has more than one URL, one and two, so which repository it names cannot be told; "
        f"edit {shown} with git config --edit, keeping one value"
    )


def test_a_step_names_a_setting_in_a_command_only_when_both_shells_read_each_character_as_written() -> None:
    letters = "abcdefghijklmnopqrstuvwxyz"
    plain = {*letters, *letters.upper(), *"0123456789", ".", "_", "/", "-"}
    for character in [*map(chr, range(0x180)), *"\u2018\u2019\u201a\u201b\u2028\u202e\u212a\uff41"]:
        setting = f"branch.a{character}b.remote"
        kept = setting_step(setting, "run it") == "run it"
        assert kept == (character in plain), repr(character)
    assert setting_step("branch.a.remote\n", "run it") != "run it"
