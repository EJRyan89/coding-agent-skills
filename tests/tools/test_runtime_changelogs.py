"""Regression suite for tools/runtime_changelogs.py, with every request answered by a stub.

No test reaches the network: each run is given a fetcher that answers from fixture changelogs, fixture release pages,
and stub page responses. The terms are read from this checkout, as a real run reads them.
"""

from __future__ import annotations

import argparse
import ast
import html
import http.client
import io
import json
import shutil
import sys
import tempfile
import unittest
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, ClassVar, override

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from guidance_record import GUIDANCE_PATH, Changelog
from markdown_literal import markdown_line
from presence_denial import denied
from test_private_folder import judged_folder_calls, recording_temporary_folders
from test_steps_in_proportion import assert_steps_in_proportion, derived_bound

from tools import captured_samples, runtime_command_lines
from tools import runtime_changelogs as watch
from tools.runtime_canary import quote
from tools.runtime_changelogs import Fetched, Term
from tools.runtime_command_lines import Fact

REPOSITORY = Path(__file__).resolve().parents[2]


def rendered(markdown: str) -> str:
    """Markdown's text as a reader sees it: each character entity markdown_line writes read back as its character."""
    return html.unescape(markdown)


def printed(facts: Sequence[Fact]) -> list[str]:
    """Each fact's line, as the watch prints it."""
    return [fact.line for fact in facts]


def shown(fact: Fact | None) -> str | None:
    return fact.line if fact is not None else None


CLAUDE_CHANGELOG = """# Changelog

## 2.1.305

- Added `--allowedTools` patterns for PowerShell
- Fixed the status line flickering
- Skills now read `model` from frontmatter
  when the session has none

## 2.1.304-0

- A prerelease entry naming --allowedTools

## 2.1.303

### Fixed

- Fixed `CLAUDE_CONFIG_DIR` being ignored under ~/.claude/skills
- Fixed the model picker

## 2.1.302

- Changed --allowedTools, already read
"""


def release(tag: str, body: str, *, prerelease: bool = False) -> dict[str, object]:
    return {"tag_name": tag, "body": body, "prerelease": prerelease, "draft": False}


CODEX_PAGES = [
    [
        release("rust-v0.165.0-alpha.1", "- `--sandbox` in an alpha", prerelease=True),
        release("rust-v0.164.0", "## Changes\n\n- `codex exec --ephemeral` keeps no session\n- Faster startup"),
    ],
    [
        release("rust-v0.163.1", "- The `--sandbox` flag reads `allow_implicit_invocation`"),
        release("rust-v0.163.0", "- `--sandbox` changed, already read"),
    ],
]

WATCHED = [
    Term("flag", "--allowedTools", "claude-code"),
    Term("flag", "--sandbox", "codex"),
    Term("flag", "--ephemeral", "codex"),
    Term("variable", "CLAUDE_CONFIG_DIR"),
    Term("path", ".claude/skills"),
    Term("frontmatter", "model"),
    Term("frontmatter", "allow_implicit_invocation"),
]

CLAUDE = Changelog("claude-code", "https://example.com/claude.md", "markdown", "2.1.302")
CODEX = Changelog("codex", "https://api.example.com/codex/releases", "github-releases", "0.163.0")


class StubFetcher:
    """Answers each address from a table; an address it does not hold answers 200 where it was asked."""

    def __init__(self, answers: dict[str, Fetched]) -> None:
        self.answers = answers
        self.requested: list[str] = []
        self.timeouts: dict[str, float] = {}

    def __call__(self, url: str, timeout: float) -> Fetched:
        self.requested.append(url)
        self.timeouts[url] = timeout
        return self.answers.get(url, Fetched(200, url, b"<html></html>"))


def answers() -> dict[str, Fetched]:
    found = {CLAUDE.url: Fetched(200, CLAUDE.url, CLAUDE_CHANGELOG.encode("utf-8"))}
    for number, page in enumerate(CODEX_PAGES, start=1):
        url = f"{CODEX.url}?per_page=30&page={number}"
        found[url] = Fetched(200, url, json.dumps(page).encode("utf-8"))
    return found


class ChangelogTests(unittest.TestCase):
    def test_a_markdown_changelog_keeps_each_newer_release_and_skips_prereleases(self) -> None:
        releases = watch.changelog_releases(CLAUDE, StubFetcher(answers()), 1.0)
        self.assertEqual(["2.1.305", "2.1.303"], [found.name for found in releases])
        self.assertEqual(
            (
                "Added `--allowedTools` patterns for PowerShell",
                "Fixed the status line flickering",
                "Skills now read `model` from frontmatter when the session has none",
            ),
            releases[0].entries,
        )

    def test_a_release_heading_is_read_as_commonmark_reads_a_heading(self) -> None:
        # A no-break space after the marks makes no heading, and a fourth level is no release; up to three spaces of
        # indentation and closing marks are a heading's, and a tab is Markdown's whitespace.
        text = "## 2.0.0\n- one\n##\u00a01.9.0\n- hidden\n#### 1.8.0\n- deep\n\nText.\n   ## 1.7.0 ##\n-\ttwo\n"
        self.assertEqual(
            [("2.0.0", ("one ##\u00a01.9.0", "hidden", "deep")), ("1.7.0", ("two",))],
            [(found.name, found.entries) for found in watch.markdown_releases(text)],
        )

    def test_a_release_heading_inside_a_list_item_or_a_fence_is_the_entry_s_text(self) -> None:
        # GitHub renders a heading indented under a list item inside the item, and a fenced one after it as code.
        text = "## 2.0.0\n- one\n  ## 1.9.0\n```\n## 1.8.0\n```\n- two\n## 1.7.0\n- three\n"
        self.assertEqual(
            [("2.0.0", ("one ## 1.9.0", "two")), ("1.7.0", ("three",))],
            [(found.name, found.entries) for found in watch.markdown_releases(text)],
        )

    def test_a_release_heading_right_after_a_quote_starts_the_release(self) -> None:
        # A heading ends a quoted paragraph rather than lazily continuing it, as GitHub renders it.
        releases = watch.markdown_releases("## 2.0.0\n- one\n> note\n## 1.9.0\n- two\n")
        self.assertEqual(["2.0.0", "1.9.0"], [found.name for found in releases])
        self.assertEqual(("two",), releases[1].entries)

    def test_github_releases_are_read_page_by_page_until_the_recorded_release(self) -> None:
        fetcher = StubFetcher(answers())
        releases = watch.changelog_releases(CODEX, fetcher, 1.0)
        self.assertEqual(["0.164.0", "0.163.1"], [found.name for found in releases])
        self.assertEqual([f"{CODEX.url}?per_page=30&page=1", f"{CODEX.url}?per_page=30&page=2"], fetcher.requested)

    def test_kept_entries_name_the_terms_they_mention_each_in_its_own_changelog(self) -> None:
        claude = printed(
            watch.changelog_lines(CLAUDE, watch.changelog_releases(CLAUDE, StubFetcher(answers()), 1.0), WATCHED)
        )
        self.assertEqual(
            [
                "CHANGELOG claude-code 2.1.302 2.1.305 5 3",
                'ENTRY claude-code 2.1.303 "CLAUDE_CONFIG_DIR .claude/skills" '
                '"Fixed `CLAUDE_CONFIG_DIR` being ignored under ~/.claude/skills"',
                'ENTRY claude-code 2.1.305 "--allowedTools" "Added `--allowedTools` patterns for PowerShell"',
                'ENTRY claude-code 2.1.305 "model" '
                '"Skills now read `model` from frontmatter when the session has none"',
            ],
            claude,
        )
        codex = printed(
            watch.changelog_lines(CODEX, watch.changelog_releases(CODEX, StubFetcher(answers()), 1.0), WATCHED)
        )
        self.assertEqual(
            [
                "CHANGELOG codex 0.163.0 0.164.0 3 2",
                'ENTRY codex 0.163.1 "--sandbox allow_implicit_invocation" '
                '"The `--sandbox` flag reads `allow_implicit_invocation`"',
                'ENTRY codex 0.164.0 "--ephemeral" "`codex exec --ephemeral` keeps no session"',
            ],
            codex,
        )

    def test_a_changelog_with_no_newer_release_lists_the_recorded_one_as_the_latest(self) -> None:
        recorded = Changelog(CLAUDE.subject, CLAUDE.url, CLAUDE.format, "2.1.305")
        releases = watch.changelog_releases(recorded, StubFetcher(answers()), 1.0)
        self.assertEqual(
            ["CHANGELOG claude-code 2.1.305 2.1.305 0 0"], printed(watch.changelog_lines(recorded, releases, WATCHED))
        )

    def test_a_changelog_that_cannot_be_fetched_or_read_stops_the_watch(self) -> None:
        cases = (
            (CLAUDE, {CLAUDE.url: Fetched(503, CLAUDE.url, reason="HTTP 503 Unavailable")}, "HTTP 503 Unavailable"),
            (CLAUDE, {CLAUDE.url: Fetched(200, CLAUDE.url, b"# Changelog\n\nNothing here.\n")}, "names no release"),
            (CODEX, {f"{CODEX.url}?per_page=30&page=1": Fetched(403, CODEX.url, reason="rate limit")}, "rate limit"),
            (CODEX, {f"{CODEX.url}?per_page=30&page=1": Fetched(200, CODEX.url, b"{")}, "did not return JSON"),
            (CODEX, {f"{CODEX.url}?per_page=30&page=1": Fetched(200, CODEX.url, b"{}")}, "not return a list"),
        )
        for changelog, table, reason in cases:
            with self.subTest(reason=reason), self.assertRaises(watch.WatchError) as caught:
                watch.changelog_releases(changelog, StubFetcher({**answers(), **table}), 1.0)
            self.assertIn(reason, str(caught.exception))

    def test_github_releases_that_never_reach_the_recorded_release_stop_the_watch(self) -> None:
        page = json.dumps([release("rust-v9.0.0", "- newer")]).encode("utf-8")
        table = {f"{CODEX.url}?per_page=30&page={n}": Fetched(200, CODEX.url, page) for n in range(1, 35)}
        with self.assertRaises(watch.WatchError) as caught:
            watch.changelog_releases(CODEX, StubFetcher(table), 1.0)
        self.assertIn("name no release 0.163.0, the read_through", str(caught.exception))


# Real changelog entries, captured with their provenance, one for each way an entry writes a term.
CAPTURED = REPOSITORY / "tests" / "fixtures" / "captured-output" / "changelogs"
PROVENANCE = Path("tests") / "fixtures" / "captured-output" / "provenance.json"
ENTRIES: dict[str, dict[str, str]] = json.loads((CAPTURED / "entries.json").read_text(encoding="utf-8"))["entries"]
COPILOT_CHANGELOG = (CAPTURED / "copilot-cli-changelog.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("term", "entry", "matched"),
    [
        pytest.param(Term("flag", "--no-remote"), "flag-after-a-slash", True, id="flag-after-a-slash"),
        pytest.param(Term("flag", "-p"), "short-flag-after-a-slash", True, id="short-flag-after-a-slash"),
        pytest.param(Term("flag", "-p"), "flag-in-parentheses-and-flag-with-a-value", True, id="flag-in-parentheses"),
        pytest.param(
            Term("flag", "--output-format"), "flag-in-parentheses-and-flag-with-a-value", True, id="flag-with-a-value"
        ),
        pytest.param(Term("flag", "--mcp-config"), "flag-in-a-code-span", True, id="flag-in-a-code-span"),
        pytest.param(Term("flag", "--resume"), "flag-with-a-value-in-a-code-span", True, id="flag-value-in-code"),
        pytest.param(Term("flag", "-C"), "flag-with-a-value-in-a-code-span", True, id="short-flag-in-code"),
        pytest.param(Term("flag", "--plugin-dir"), "flag-inside-a-longer-flag", True, id="flag"),
        pytest.param(Term("flag", "--plugin"), "flag-inside-a-longer-flag", False, id="flag-prefix"),
        pytest.param(Term("flag", "-p"), "flag-inside-a-longer-flag", False, id="short-flag-inside-a-longer-one"),
        pytest.param(Term("variable", "NO_PROXY"), "variables-as-words", True, id="variable"),
        pytest.param(Term("variable", "ALL_PROXY"), "variables-as-words", True, id="variable-ending-the-entry"),
        pytest.param(Term("variable", "COPILOT_HOME"), "variable-and-path-as-words", True, id="variable-first"),
        pytest.param(Term("variable", "HOME"), "variable-and-path-as-words", False, id="variable-suffix"),
        pytest.param(Term("variable", "TERM"), "one-word-variable-in-a-code-span", True, id="one-word-variable-code"),
        pytest.param(Term("variable", "HOME"), "one-word-variable-after-a-dollar", True, id="one-word-variable-dollar"),
        pytest.param(Term("variable", "VAR"), "one-word-variable-in-braces", True, id="one-word-variable-braces"),
        pytest.param(Term("path", ".claude/skills"), "path-in-a-code-span", True, id="path-in-a-code-span"),
        pytest.param(Term("path", ".agents/skills"), "variable-and-path-as-words", True, id="path-under-the-home"),
        pytest.param(Term("path", ".agents/skills"), "path-split-by-a-parenthesis", False, id="path-split"),
        pytest.param(Term("frontmatter", "allowed-tools"), "hyphenated-key-in-a-code-span", True, id="hyphenated-key"),
        pytest.param(Term("frontmatter", "model"), "one-word-key-in-a-code-span", True, id="plain-key-in-code"),
        pytest.param(Term("frontmatter", "model"), "one-word-key-as-a-word", False, id="plain-key-as-a-word"),
    ],
)
def test_a_term_matches_only_where_a_real_entry_names_it(term: Term, entry: str, matched: bool) -> None:
    captured = ENTRIES[entry]
    assert (watch.matching(captured["entry"], captured["changelog"], [term]) == [term.text]) is matched


@pytest.mark.parametrize(
    ("body", "entries"),
    [
        # A block that starts at the list's indentation ends the entry, and is left out as prose no bullet opens is.
        pytest.param("- one\n> note\n", ("one",), id="quote"),
        pytest.param("- one\n> note\n> more\n- two\n", ("one", "two"), id="quote-then-a-bullet"),
        pytest.param("- one\n### Fixed\n- two\n", ("one", "two"), id="heading"),
        pytest.param("- one\n```\n- code\n```\n- two\n", ("one", "two"), id="fence"),
        pytest.param("- one\n---\nprose\n- two\n* * *\n", ("one", "two"), id="thematic-break"),
        pytest.param("- one\n\n> note\n", ("one",), id="quote-after-a-blank-line"),
        # A line indented as far as the item's content is the item's, and so is a lazy continuation of its paragraph.
        pytest.param("- one\n  > note\n", ("one > note",), id="quote-in-the-item"),
        pytest.param("- one\n  ```\n  - code\n  ```\n", ("one ``` - code ```",), id="fence-in-the-item"),
        pytest.param("- one\nlazy\n- two\n", ("one lazy", "two"), id="lazy-continuation"),
        pytest.param("- one\n\n  more\nlazy\n", ("one more lazy",), id="paragraph-after-a-blank-line"),
        pytest.param("- one\n\nprose\n", ("one",), id="prose-after-a-blank-line"),
        pytest.param("- a\n  - b\n  > note\n", ("a > note", "b"), id="quote-in-the-outer-item"),
        pytest.param("- one\n      - deep\n", ("one - deep",), id="deep-marker-continues-the-paragraph"),
        # A numbered or `+` item is no entry, but a bullet nested in it is, measured from that item's content.
        pytest.param(
            "1. Added hooks\n    - a `--resume` flag\n    - a `CLAUDE_ENV` variable\n",
            ("a `--resume` flag", "a `CLAUDE_ENV` variable"),
            id="bullets-in-a-numbered-item",
        ),
        pytest.param(
            "- one\n1. Added hooks\n    - a `--resume` flag\n", ("one", "a `--resume` flag"), id="after-a-list"
        ),
        pytest.param("10. x\n    - y\n", ("y",), id="bullet-in-a-wide-numbered-item"),
        pytest.param("1. x\n\n    - y\n", ("y",), id="bullet-after-a-blank-line-in-a-numbered-item"),
        pytest.param("+ x\n    - y\n", ("y",), id="bullet-in-a-plus-item"),
        pytest.param("- a\n  1. b\n     more\n- c\n", ("a 1. b more", "c"), id="numbered-item-in-a-bullet"),
        # A numbered marker that leaves the bullet opens the next list's item, whatever its number, even after the
        # bullet's paragraph, so its text is no entry's.
        pytest.param("- a\n2. b\n- c\n", ("a", "c"), id="numbered-item-leaving-a-bullet"),
        # A marker with nothing after it cannot interrupt the bullet's paragraph, so it is that paragraph's text.
        pytest.param("- s\n  * \n", ("s *",), id="empty-marker-under-a-bullet-s-text"),
        # A fence left open in a bullet ends where the bullet does, as GitHub renders it, so a line at the margin
        # leaves the entry and the next bullets are entries of their own.
        pytest.param("- a\n  ```\n  x\nfoo\n- b\n- c\n", ("a ``` x", "b", "c"), id="open-fence-ending-with-its-bullet"),
        # A heading with no text ends the entry as any heading does.
        pytest.param("- one\n#\ntext\n", ("one",), id="empty-heading"),
        # Each case below was checked against `gh api markdown`, whose HTML follows it, each line break in it made a
        # space and none kept between tags. A line at the margin after an item's indented code leaves the item, since
        # only a paragraph continues lazily.
        # <ul><li><p>item</p><pre><code>code</code></pre></li></ul><p>lazy</p>
        pytest.param("- item\n\n      code\nlazy\n", ("item code",), id="margin-line-after-indented-code"),
        # A bullet in a quote is an entry, and joins its lines without the quote's markers.
        # <blockquote><ul><li>quoted more</li></ul></blockquote><ul><li>two</li></ul>
        pytest.param("> - quoted\n> more\n- two\n", ("quoted more", "two"), id="bullet-in-a-quote"),
        # <ol><li>a<blockquote><ul><li>b c d</li></ul></blockquote></li></ol>
        pytest.param("1. a\n   > - b\n   >   c\n   d\n", ("b c d",), id="bullet-in-a-quote-in-a-numbered-item"),
        # Two bullets open on one line are two entries, the outer first, holding the line under the blank one.
        # <ul><li><ul><li>inner</li></ul><p>outer</p></li></ul>
        pytest.param("- - inner\n\n  outer\n", ("outer", "inner"), id="two-bullets-on-one-line"),
    ],
)
def test_a_bullets_entry_holds_the_lines_github_renders_in_its_list_item(body: str, entries: tuple[str, ...]) -> None:
    assert [("2.0.0", entries)] == [
        (found.name, found.entries) for found in watch.markdown_releases("## 2.0.0\n" + body)
    ]


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param(lambda depth: "1. " * depth + "x\n" + "lazy\n" * depth, id="lazy-lines-under-numbered-items"),
        pytest.param(lambda depth: "- " * depth + "x\n" + "lazy\n" * depth, id="lazy-lines-under-bullets"),
    ],
)
def test_lines_under_deep_items_take_work_in_proportion_to_them(shape: Callable[[int], str]) -> None:
    # Each line finds its entry once: a reader that climbed the items holding it at each line, the form this reading
    # replaced, took steps growing 61.4 times for eight times the lines under numbered items and 57.8 under bullets,
    # against 8.0 for this reading in both; the bound is derived from the nearer pair.
    small, large = shape(300).splitlines(), shape(300 * 8).splitlines()
    assert_steps_in_proportion(watch.bullet_entries, small, large, 8, derived_bound(7.971, 57.826))


CODEX_RELEASES = json.loads((CAPTURED / "codex-releases.json").read_text(encoding="utf-8"))


def test_a_real_codex_releases_page_is_read_by_release_with_its_prerelease_left_out() -> None:
    releases = watch.github_releases(CODEX_RELEASES, "https://api.github.com/repos/openai/codex/releases")
    assert [release.release for release in releases] == [(0, 164, 0), (0, 163, 0)]
    assert releases[0].entries[-1] == (
        "CLI configuration overrides are preserved when `-c` or `--config` appears at multiple subcommand levels. "
        "(#56022)"
    )
    assert watch.matching(releases[0].entries[-1], "codex", [Term("flag", "-c", "codex")]) == ["-c"]
    changelog = Changelog("codex", "https://example.com/releases", "github-releases", "0.163.0")
    url = f"{changelog.url}?per_page=30&page=1"
    fetcher = StubFetcher({url: Fetched(200, url, json.dumps(CODEX_RELEASES).encode("utf-8"))})
    assert [release.name for release in watch.changelog_releases(changelog, fetcher, 1.0)] == ["0.164.0"]


# No captured changelog writes a variable in PowerShell's or cmd's form, so these two entries are written here.
@pytest.mark.parametrize(
    "entry", [pytest.param("reads $env:PATH on Windows", id="powershell"), pytest.param("%PATH% is read", id="cmd")]
)
def test_a_one_word_variable_matches_in_a_windows_shells_form(entry: str) -> None:
    assert watch.matching(entry, "codex", [Term("variable", "PATH")]) == ["PATH"]


def test_a_real_copilot_release_without_a_bullet_is_listed_as_unread_beside_the_count_read() -> None:
    changelog = Changelog("copilot-cli", "https://example.com/copilot.md", "markdown", "1.0.53")
    text = (CAPTURED / "copilot-cli-release-without-entries.md").read_bytes()
    releases = watch.changelog_releases(changelog, StubFetcher({changelog.url: Fetched(200, changelog.url, text)}), 1.0)
    assert printed(watch.changelog_lines(changelog, releases, WATCHED)) == [
        "CHANGELOG copilot-cli 1.0.53 1.0.54 0 0",
        'UNREAD copilot-cli 1.0.54 "no bullet in its text: Fixes and changes"',
    ]


def test_a_real_codex_release_without_a_bullet_is_listed_as_unread_and_its_neighbour_is_read() -> None:
    page = json.loads((CAPTURED / "codex-release-without-entries.json").read_text(encoding="utf-8"))
    changelog = Changelog("codex", "https://example.com/releases", "github-releases", "0.148.0")
    url = f"{changelog.url}?per_page=30&page=1"
    later = [*page, release("rust-v0.148.0", "- read before")]
    releases = watch.changelog_releases(
        changelog, StubFetcher({url: Fetched(200, url, json.dumps(later).encode())}), 1.0
    )
    full = "https://github.com/openai/codex/compare/rust-v0.149.0...rust-v0.149.1"
    assert printed(watch.changelog_lines(changelog, releases, [Term("path", ".claude/skills")])) == [
        "CHANGELOG codex 0.148.0 0.149.1 2 0",
        f'UNREAD codex 0.149.1 "no bullet in its text: Full Changelog: {full}"',
    ]


def test_a_release_whose_entries_are_a_numbered_list_or_which_is_empty_is_unread_never_a_silent_zero() -> None:
    # The issue's reproduction: no captured changelog numbers its entries, so this one is written here.
    text = (
        "## 2.1.303\n\n  ### Removed\n1. Removed the `--allowedTools` flag\n\n"
        "## 2.1.302.5\n\n## 2.1.302\n\n- Already read\n"
    )
    releases = watch.changelog_releases(CLAUDE, StubFetcher({CLAUDE.url: Fetched(200, CLAUDE.url, text.encode())}), 1.0)
    assert printed(watch.changelog_lines(CLAUDE, releases, WATCHED)) == [
        "CHANGELOG claude-code 2.1.302 2.1.303 0 0",
        'UNREAD claude-code 2.1.302.5 "its text is empty"',
        'UNREAD claude-code 2.1.303 "no bullet in its text: 1. Removed the `--allowedTools` flag"',
    ]
    # A GitHub release whose body is null reads as one whose text is empty.
    unnamed = watch.github_releases([{"tag_name": "rust-v0.150.0", "body": None}], "https://example.com/releases")
    assert [(found.name, found.entries, found.unread) for found in unnamed] == [("0.150.0", (), "its text is empty")]


def test_a_release_that_is_not_an_object_is_refused_by_its_place_rather_than_passed_over() -> None:
    url = "https://example.com/releases"
    for member, kind in (("v0.150.0", "str"), (None, "NoneType"), ([{"tag_name": "v0.150.0"}], "list")):
        with pytest.raises(watch.WatchError) as caught:
            watch.github_releases([{"tag_name": "rust-v0.151.0", "body": "- Fixed."}, member], url)
        assert str(caught.value) == f"{url} returned release 1, {kind}, which is not an object"
    # A draft or a prerelease is still passed over.
    drafts = [{"tag_name": "v0.152.0", "draft": True}, {"tag_name": "v0.153.0", "prerelease": True}]
    assert watch.github_releases(drafts, url) == []


def test_a_read_through_the_changelog_never_names_stops_the_watch() -> None:
    typo = Changelog(CLAUDE.subject, CLAUDE.url, CLAUDE.format, "2.1.3020")
    with pytest.raises(watch.WatchError) as caught:
        watch.changelog_releases(typo, StubFetcher(answers()), 1.0)
    assert str(caught.value) == (
        f"the claude-code changelog {CLAUDE.url} names no release 2.1.3020, the read_through {GUIDANCE_PATH} "
        "records for claude-code"
    )
    pages = {f"{CODEX.url}?per_page=30&page=1": Fetched(200, CODEX.url, json.dumps(CODEX_PAGES[0]).encode())}
    pages[f"{CODEX.url}?per_page=30&page=2"] = Fetched(200, CODEX.url, b"[]")
    with pytest.raises(watch.WatchError) as caught:
        watch.changelog_releases(CODEX, StubFetcher(pages), 1.0)
    assert "name no release 0.163.0, the read_through" in str(caught.value)


def test_github_releases_are_read_past_an_older_backport_to_the_recorded_release() -> None:
    backport = [release("rust-v0.164.0", "- newer"), release("rust-v0.162.1", "- a backported fix")]
    pages = [backport, [release("rust-v0.163.1", "- also newer"), release("rust-v0.163.0", "- read")]]
    table = {
        f"{CODEX.url}?per_page=30&page={number}": Fetched(200, CODEX.url, json.dumps(page).encode())
        for number, page in enumerate(pages, start=1)
    }
    fetcher = StubFetcher(table)
    assert [found.name for found in watch.changelog_releases(CODEX, fetcher, 1.0)] == ["0.164.0", "0.163.1"]
    assert len(fetcher.requested) == 2


def test_a_quoted_reason_reaches_the_summary_whole_with_each_run_of_spaces_made_one() -> None:
    # The reason is written through markdown_line, which makes each run of whitespace one space, as free text on one
    # line takes it; every word of it reaches the cell.
    facts = [
        Fact("CHANGELOG", ("copilot-cli", "1.0.53", "1.0.54", "0", "0")),
        Fact("UNREAD", ("copilot-cli", "1.0.54", " no bullet  in its text:   Fixes  and changes "), (2,)),
    ]
    assert "| 1.0.54 | none read | no bullet in its text: Fixes and changes |\n" in rendered(watch.summary(facts))


def test_a_changelog_s_own_text_reaches_the_summary_as_literal_text_on_one_line() -> None:
    # A fetched release, entry, or reason may hold a comment, a link, a mention, a pipe, a backslash, or a line break:
    # each reaches the step summary as text in its one cell or line.
    hostile = "<!-- [x](https://example.com) @user \\| a\rb"
    literal = "&lt;&#33;&#45;&#45; &#91;x&#93;&#40;https&#58;&#47;&#47;example&#46;com&#41; &#64;user &#92;&#124; a b"
    facts = [
        Fact("UNREADABLE_CHANGELOG", ("claude-code", hostile), (1,)),
        Fact("CHANGELOG", ("copilot-cli", "1.0.53", "1.0.54", "1", "1")),
        Fact("UNREAD", ("copilot-cli", hostile, hostile), (2,)),
        Fact("ENTRY", ("copilot-cli", hostile, hostile, hostile), (2, 3)),
    ]
    text = watch.summary(facts)
    assert f"\n### claude-code: not read\n\n{literal}\n" in text
    assert f"\n| {literal} | none read | {literal} |\n" in text
    assert f"\n| {literal} | {literal} | {literal} |\n" in text
    for live in ("<", "[", "](", "@user", "\\"):
        assert live not in text


def test_a_heading_a_sample_row_and_a_page_line_are_written_through_markdown_line() -> None:
    # The exact bytes each writes, so a site that stopped encoding would fail here and not only once rendered.
    facts = [
        Fact("CHANGELOG", ("codex", "0.163.0", "0.164.0", "0", "0")),
        Fact("SAMPLE_BEHIND", ("codex", "codex/<!-- x.txt", "0.163.0", "0.164.0")),
        Fact("MOVED", ("https://example.com/a", "https://example.com/[x](y) @user")),
    ]
    text = watch.summary(facts)
    assert "\n### codex: releases after 0&#46;163&#46;0, up to 0&#46;164&#46;0\n" in text
    assert "\n| codex | codex&#47;&lt;&#33;&#45;&#45; x&#46;txt | 0&#46;163&#46;0 | 0&#46;164&#46;0 |\n" in text
    assert (
        "\n- MOVED https&#58;&#47;&#47;example&#46;com&#47;a "
        "https&#58;&#47;&#47;example&#46;com&#47;&#91;x&#93;&#40;y&#41; &#64;user\n"
    ) in text


def test_the_line_for_no_watched_entry_is_pinned_once() -> None:
    # The one pin of the constant's text; every other test takes it from the constant.
    assert watch.NO_WATCHED_ENTRY == "No entry read mentions a watched term."


def test_the_summary_says_how_many_entries_it_read_and_tables_each_unread_release() -> None:
    facts = [
        Fact("CHANGELOG", ("copilot-cli", "1.0.53", "1.0.54", "0", "0")),
        Fact("UNREAD", ("copilot-cli", "1.0.54", "no bullet in its text: Fixes | changes"), (2,)),
        Fact("CHANGELOG", ("claude-code", "2.1.302", "2.1.303", "4", "0")),
        Fact("CHANGELOG", ("codex", "0.163.0", "0.164.0", "3", "1")),
        Fact("ENTRY", ("codex", "0.164.0", "-c", "Read -c twice"), (2, 3)),
    ]
    written = watch.summary(facts)
    # A pipe in a reason stays one entity inside its cell, as markdown_line writes each punctuation character.
    assert "| 1&#46;0&#46;54 | none read | no bullet in its text&#58; Fixes &#124; changes |\n" in written
    text = rendered(written)
    assert (
        "\n\n### codex: releases after 0.163.0, up to 0.164.0\n\nEntries read: 3.\n\n| Release | Terms | Entry |\n"
    ) in text
    assert (
        "\n\n### copilot-cli: releases after 1.0.53, up to 1.0.54\n\nEntries read: 0.\n\n"
        f"{watch.NO_WATCHED_ENTRY}\n\n| Release | Terms | Entry |\n| --- | --- | --- |\n"
        "| 1.0.54 | none read | no bullet in its text: Fixes | changes |\n"
    ) in text
    assert (
        "### claude-code: releases after 2.1.302, up to 2.1.303\n\nEntries read: 4.\n\n"
        f"{watch.NO_WATCHED_ENTRY}\n\n\n### codex"
    ) in text


@pytest.mark.parametrize(
    ("path", "content", "read", "reason"),
    [
        pytest.param(
            "tools/module.py", b"x = '\xff'\n", watch.variable_terms, "cannot read tools/module.py", id="python"
        ),
        pytest.param(
            "tools/module.py", b"def broken(:\n", watch.variable_terms, "cannot read tools/module.py", id="syntax"
        ),
        pytest.param(
            "skills/example/SKILL.md",
            b"---\nname: example\n---\n\n\xff ${CLAUDE_SKILL_DIR}\n",
            watch.variable_terms,
            "cannot read skills/example/SKILL.md",
            id="markdown",
        ),
        pytest.param(
            "skills/example/SKILL.md",
            b"# No frontmatter\n",
            watch.frontmatter_terms,
            "cannot read the frontmatter of skills/example/SKILL.md",
            id="frontmatter",
        ),
        pytest.param(
            "agents/example.md",
            b"---\nname: \xff\n---\n",
            watch.frontmatter_terms,
            "cannot read the frontmatter of agents/example.md",
            id="frontmatter-not-utf-8",
        ),
    ],
)
def test_code_the_terms_cannot_be_read_from_stops_the_watch_naming_the_file(
    tmp_path: Path, path: str, content: bytes, read: Callable[[Path], object], reason: str
) -> None:
    (tmp_path / path).parent.mkdir(parents=True)
    (tmp_path / path).write_bytes(content)
    with pytest.raises(watch.WatchError) as caught:
        read(tmp_path)
    assert str(caught.value).startswith(f"{reason}: ")


def test_markdown_is_read_as_utf_8_whatever_the_platforms_codec(tmp_path: Path) -> None:
    skill = tmp_path / "skills" / "example" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes("---\nname: example\n---\n\nRésumé ${CAFÉ_VARIABLE} and ${CLAUDE_SKILL_DIR}\n".encode())
    assert watch.variable_terms(tmp_path) == [Term("variable", "CLAUDE_SKILL_DIR")]


def test_the_versions_a_changelog_is_read_across_are_its_recorded_one_and_each_newer_release() -> None:
    changelog = Changelog("copilot-cli", "https://example.com/copilot.md", "markdown", "1.0.100")
    fetcher = StubFetcher({changelog.url: Fetched(200, changelog.url, COPILOT_CHANGELOG.encode("utf-8"))})
    releases = watch.changelog_releases(changelog, fetcher, 1.0)
    assert watch.versions_read(changelog, releases) == [(1, 0, 100), (1, 0, 103), (1, 0, 102), (1, 0, 101)]


def test_a_release_is_read_by_its_numbers_and_one_that_is_none_stops_the_watch() -> None:
    assert watch.release_number("0.160.0") == (0, 160, 0)
    for text in ("1.0.0-rc.1", "v1.0.0", "1." + "9" * 4301):
        with pytest.raises(watch.WatchError) as caught:
            watch.release_number(text)
        assert str(caught.value) == f"{json.dumps(text)} is not a release of numbers joined by dots"


def test_a_flag_is_matched_only_in_its_own_runtimes_changelog() -> None:
    flag = Term("flag", "--sandbox", "codex")
    assert watch.matching("the --sandbox flag", "copilot-cli", [flag]) == []
    assert watch.matching("the --sandbox flag", "codex", [flag]) == ["--sandbox"]


@pytest.mark.parametrize(
    ("fetched", "line"),
    [
        pytest.param(Fetched(200, "https://example.com/a"), None, id="where-asked"),
        pytest.param(Fetched(200, "https://example.com/a/#top"), None, id="slash-and-fragment"),
        pytest.param(
            Fetched(200, "https://example.com/b"), "MOVED https://example.com/a https://example.com/b", id="moved"
        ),
        pytest.param(Fetched(404, "https://example.com/a"), "GONE https://example.com/a 404", id="not-found"),
        pytest.param(Fetched(410, "https://example.com/a"), "GONE https://example.com/a 410", id="gone"),
        pytest.param(
            Fetched(403, "https://example.com/a", reason="HTTP 403 Forbidden"),
            'UNREADABLE https://example.com/a "HTTP 403 Forbidden"',
            id="forbidden",
        ),
        pytest.param(
            Fetched(0, "https://example.com/a", reason="timed out"),
            'UNREADABLE https://example.com/a "timed out"',
            id="unreachable",
        ),
    ],
)
def test_a_page_is_reported_only_when_it_moved_is_gone_or_cannot_be_read(fetched: Fetched, line: str | None) -> None:
    assert shown(watch.page_line("https://example.com/a", fetched)) == line


VARIABLES_MODULE = """
import os
from os import environ
NAME = "FROM_CONSTANT"
PROXY_VARIABLES = ("HTTPS_PROXY", "lowercase_proxy")
SETTING_VARIABLES = {"FROM_DICT_COLLECTION": "1"}
SETTINGS = {"NOT_A_COLLECTION": "1"}
def f(env, environment, variables, settings):
    os.environ["FROM_SUBSCRIPT"]
    env.get("FROM_GET")
    environ.pop(NAME)
    os.getenv("FROM_GETENV")
    "FROM_IN" in environment
    {**environment, "FROM_SPREAD": "1"}
    settings["NOT_AN_ENVIRONMENT"]
    {"NOT_SPREAD": 1}
    variables.get("NOT_A_MAPPING_NAME")
"""


def test_the_variables_a_module_reads_or_sets_are_its_environment_keys_only() -> None:
    tree = ast.parse(VARIABLES_MODULE)
    assert watch.module_variables(tree, watch.module_constants(tree)) == {
        "FROM_CONSTANT",
        "HTTPS_PROXY",
        "FROM_SUBSCRIPT",
        "FROM_GET",
        "FROM_GETENV",
        "FROM_IN",
        "FROM_SPREAD",
        "FROM_DICT_COLLECTION",
    }


class RepositoryTermsTests(unittest.TestCase):
    """The terms read from this checkout hold what its code uses, each pinned here by its literal."""

    terms: ClassVar[list[Term]]

    @classmethod
    @override
    def setUpClass(cls) -> None:
        cls.terms = watch.terms(REPOSITORY)

    def texts(self, kind: str, subject: str | None = None) -> set[str]:
        return {term.text for term in self.terms if term.kind == kind and term.subject == subject}

    def test_flags_come_from_each_runtimes_command_line_builders(self) -> None:
        self.assertLessEqual({"-p", "--allowedTools", "--setting-sources"}, self.texts("flag", "claude-code"))
        self.assertLessEqual({"--sandbox", "--skip-git-repo-check"}, self.texts("flag", "codex"))
        self.assertLessEqual({"--add-dir", "--no-custom-instructions"}, self.texts("flag", "copilot-cli"))

    def test_variables_paths_and_keys_come_from_the_code_the_deployer_and_skills_run(self) -> None:
        self.assertLessEqual(
            {"CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "COPILOT_AUTO_UPDATE", "CLAUDE_SKILL_DIR"},
            self.texts("variable"),
        )
        # The setting the canaries and the skill evaluations start Claude Code with, so no CLAUDE.md above a throwaway
        # home loads: a release that renames or drops it must reach the watch.
        self.assertIn("CLAUDE_CODE_DISABLE_CLAUDE_MDS", self.texts("variable"))
        self.assertLessEqual(
            {".claude/skills", ".agents/skills", ".claude/agents", ".copilot/skills", "agents/openai.yaml"},
            self.texts("path"),
        )
        self.assertLessEqual(
            {"allowed-tools", "argument-hint", "disable-model-invocation", "allow_implicit_invocation"},
            self.texts("frontmatter"),
        )

    def test_each_term_is_listed_once_in_kind_order(self) -> None:
        self.assertEqual(len(self.terms), len(set(self.terms)))
        kinds = [term.kind for term in self.terms]
        self.assertEqual(sorted(kinds, key=watch.KINDS.index), kinds)

    def test_the_configuration_folders_variables_are_terms_where_no_signed_out_environment_is_built(self) -> None:
        # Where GitHub CLI sits beside Node.js, as Homebrew installs both on macOS, signed_out raises Unsafe.
        def unsafe(*_: object) -> dict[str, str]:
            raise runtime_command_lines.Unsafe("GitHub CLI is beside Node.js")

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(runtime_command_lines, "signed_out", unsafe)
            terms = watch.terms(REPOSITORY)
        variables = {term.text for term in terms if term.kind == "variable"}
        self.assertLessEqual({"CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "GH_CONFIG_DIR"}, variables)


class MainTests(unittest.TestCase):
    """A run over this checkout's guidance record, with every request answered by a stub."""

    def table(self) -> dict[str, Fetched]:
        record = watch.read_record(REPOSITORY)
        table: dict[str, Fetched] = {}
        for changelog in record.changelogs:
            if changelog.format == "markdown":
                text = f"## 99.0.0\n\n- Changed --allowedTools and `allowed-tools`\n\n## {changelog.read_through}\n"
                table[changelog.url] = Fetched(200, changelog.url, text.encode("utf-8"))
            else:
                url = f"{changelog.url}?per_page=30&page=1"
                page = [release("rust-v99.0.0", "- Nothing watched"), release(f"v{changelog.read_through}", "")]
                table[url] = Fetched(200, url, json.dumps(page).encode("utf-8"))
        moved, gone = record.pages[0].url, record.pages[1].url
        table[moved] = Fetched(200, "https://example.com/moved")
        table[gone] = Fetched(404, gone, reason="HTTP 404 Not Found")
        return table

    def run_main(self, table: dict[str, Fetched], *arguments: str) -> tuple[int, list[str]]:
        with pytest.MonkeyPatch.context() as patch:
            printed: list[str] = []
            patch.setattr("builtins.print", lambda line: printed.append(line))
            code = watch.main(list(arguments), fetcher=StubFetcher(table), top=REPOSITORY)
        return code, printed

    def test_a_summary_that_cannot_be_appended_to_fails_by_name_after_the_findings(self) -> None:
        # A folder in the summary's place, which no file can be opened for appending at.
        summary = Path(self.enterContext(tempfile.TemporaryDirectory()))
        code, lines = self.run_main(self.table(), "--summary", str(summary))
        self.assertEqual(1, code, lines)
        self.assertTrue(lines[-1].startswith(f"FAILED cannot append the findings to {summary}: "), lines[-1])
        self.assertTrue(any(line.startswith("CHANGELOG codex ") for line in lines[:-1]), lines)

    def test_findings_are_listed_and_written_to_the_summary_and_never_fail_the_run(self) -> None:
        record = watch.read_record(REPOSITORY)
        summary = Path(self.enterContext(tempfile.TemporaryDirectory())) / "summary.md"
        code, lines = self.run_main(self.table(), "--summary", str(summary))
        self.assertEqual(0, code, lines)
        self.assertEqual([f"TERMS {kind}" for kind in watch.KINDS], [line.rsplit(" ", 1)[0] for line in lines[:4]])
        codex = next(changelog for changelog in record.changelogs if changelog.subject == "codex")
        self.assertIn(f"CHANGELOG codex {codex.read_through} 99.0.0 1 0", lines)
        self.assertIn(
            'ENTRY claude-code 99.0.0 "--allowedTools allowed-tools" "Changed --allowedTools and `allowed-tools`"',
            lines,
        )
        self.assertIn(f"MOVED {record.pages[0].url} https://example.com/moved", lines)
        self.assertIn(f"GONE {record.pages[1].url} 404", lines)
        text = rendered(summary.read_text(encoding="utf-8"))
        self.assertIn("| 99.0.0 | --allowedTools allowed-tools | Changed --allowedTools and `allowed-tools` |", text)
        self.assertIn(f"- MOVED {record.pages[0].url} https://example.com/moved", text)
        self.assertIn(watch.NO_WATCHED_ENTRY, text)
        # Every runtime's latest release is 99.0.0 here, so every captured sample of a runtime's output is behind it,
        # and one of gh's or git's alone, whose releases no changelog here records, never is.
        samples = json.loads((REPOSITORY / PROVENANCE).read_text(encoding="utf-8"))["samples"]
        recorded = samples["changelogs/copilot-cli-changelog.md"]["versions"]["copilot-cli"]
        self.assertIn(f"SAMPLE_BEHIND copilot-cli changelogs/copilot-cli-changelog.md {recorded} 99.0.0", lines)
        self.assertIn(f"| copilot-cli | changelogs/copilot-cli-changelog.md | {recorded} | 99.0.0 |", text)
        behind = {line.split(" ")[2] for line in lines if line.startswith("SAMPLE_BEHIND ")}
        watched = {changelog.subject for changelog in record.changelogs}
        self.assertEqual({path for path, sample in samples.items() if watched & set(sample["versions"])}, behind)
        self.assertIn("gh/pr-view.json", set(samples) - behind)

    def test_a_sample_at_its_runtimes_latest_release_is_not_behind(self) -> None:
        table = self.table()
        record = watch.read_record(REPOSITORY)
        for changelog in record.changelogs:
            if changelog.format == "markdown":
                table[changelog.url] = Fetched(200, changelog.url, f"## {changelog.read_through}\n".encode())
            else:
                url = f"{changelog.url}?per_page=30&page=1"
                page = [release(f"v{changelog.read_through}", "")]
                table[url] = Fetched(200, url, json.dumps(page).encode("utf-8"))
        samples = json.loads((REPOSITORY / PROVENANCE).read_text(encoding="utf-8"))["samples"]
        latest = {changelog.subject: changelog.read_through for changelog in record.changelogs}
        expected = {
            path
            for path, sample in samples.items()
            if any(
                tuple(map(int, version.split("."))) < tuple(map(int, latest[runtime].split(".")))
                for runtime, version in sample["versions"].items()
                if runtime in latest
            )
        }
        code, lines = self.run_main(table)
        self.assertEqual(0, code, lines)
        self.assertEqual(expected, {line.split(" ")[2] for line in lines if line.startswith("SAMPLE_BEHIND ")})

    def test_the_summary_tables_each_sample_behind_or_says_none_is(self) -> None:
        def section(facts: list[Fact]) -> str:
            text = rendered(watch.summary(facts))
            return text[text.index("### Captured samples") : text.index("### Guidance pages")]

        behind = [
            Fact("SAMPLE_BEHIND", ("codex", "codex/version.txt", "0.163.0", "0.164.0")),
            Fact("SAMPLE_BEHIND", ("copilot-cli", "copilot/skill-list.json", "1.0.103", "1.0.104")),
        ]
        self.assertEqual(
            "### Captured samples\n\n"
            "| Runtime | Sample | Recorded | Latest |\n"
            "| --- | --- | --- | --- |\n"
            "| codex | codex/version.txt | 0.163.0 | 0.164.0 |\n"
            "| copilot-cli | copilot/skill-list.json | 1.0.103 | 1.0.104 |\n\n",
            section(behind),
        )
        self.assertEqual(
            "### Captured samples\n\nNo captured sample is older than its runtime's latest release.\n\n", section([])
        )

    def test_a_sample_whose_path_holds_a_space_keeps_each_value_in_its_own_column(self) -> None:
        # The summary reads the values the watch carries, so a space in the path moves no later field.
        samples = [captured_samples.Sample("codex/old run.txt", {"codex": (0, 163, 0)}, "2026-10-01", "a start")]
        facts = runtime_command_lines.behind_facts(samples, "codex", (0, 164, 0), "codex")
        self.assertEqual(["SAMPLE_BEHIND codex codex/old run.txt 0.163.0 0.164.0"], printed(facts))
        self.assertIn("| codex | codex/old run.txt | 0.163.0 | 0.164.0 |\n", rendered(watch.summary(facts)))

    def test_a_blank_line_ends_the_releases_table_before_the_samples_heading(self) -> None:
        # A line that is not blank there would join the releases table and break its rendering in the step summary.
        facts = [
            Fact("CHANGELOG", ("codex", "0.163.0", "0.164.0", "1", "1")),
            Fact("ENTRY", ("codex", "0.164.0", "-c", "Read -c twice"), (2, 3)),
        ]
        self.assertIn("| 0.164.0 | -c | Read -c twice |\n\n### Captured samples\n", rendered(watch.summary(facts)))

    def test_a_flag_the_code_passes_only_before_a_release_it_reads_is_watched(self) -> None:
        # Copilot CLI 1.0.103 retired --no-remote, which the code still passes to the releases before it.
        top = Path(self.enterContext(tempfile.TemporaryDirectory()))
        record = json.loads((REPOSITORY / GUIDANCE_PATH).read_text(encoding="utf-8"))
        copilot = next(changelog for changelog in record["changelogs"] if changelog["subject"] == "copilot-cli")
        copilot["read_through"] = "1.0.100"
        (top / GUIDANCE_PATH).parent.mkdir(parents=True)
        (top / GUIDANCE_PATH).write_text(json.dumps(record), encoding="utf-8")
        (top / PROVENANCE).parent.mkdir(parents=True)
        (top / PROVENANCE).write_bytes((REPOSITORY / PROVENANCE).read_bytes())
        table = {**self.table(), copilot["url"]: Fetched(200, copilot["url"], COPILOT_CHANGELOG.encode("utf-8"))}
        with pytest.MonkeyPatch.context() as patch:
            printed: list[str] = []
            patch.setattr("builtins.print", lambda line: printed.append(line))
            code = watch.main([], fetcher=StubFetcher(table), top=top)
        self.assertEqual(0, code, printed)
        retired = ENTRIES["flag-after-a-slash"]["entry"]
        self.assertIn(f'ENTRY copilot-cli 1.0.103 "--no-remote" "{retired}"', printed)

    def test_every_request_is_given_the_timeout_the_run_was_given(self) -> None:
        fetcher = StubFetcher(self.table())
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("builtins.print", lambda line: None)
            self.assertEqual(0, watch.main(["--timeout", "7.5"], fetcher=fetcher, top=REPOSITORY))
        record = watch.read_record(REPOSITORY)
        self.assertTrue({changelog.url for changelog in record.changelogs} & set(fetcher.timeouts))
        self.assertTrue({page.url for page in record.pages} <= set(fetcher.timeouts))
        self.assertEqual({7.5}, set(fetcher.timeouts.values()))

    def test_a_changelog_that_cannot_be_read_is_listed_and_the_others_and_the_pages_keep_their_watch(self) -> None:
        record = watch.read_record(REPOSITORY)
        for failing in record.changelogs:
            url = failing.url if failing.format == "markdown" else f"{failing.url}?per_page=30&page=1"
            summary = Path(self.enterContext(tempfile.TemporaryDirectory())) / "summary.md"
            table = {**self.table(), url: Fetched(504, url, reason="HTTP 504 Gateway Timeout")}
            with self.subTest(subject=failing.subject):
                code, lines = self.run_main(table, "--summary", str(summary))
                self.assertEqual(1, code, lines)
                unreadable = [line for line in lines if line.startswith("UNREADABLE_CHANGELOG ")]
                self.assertEqual(1, len(unreadable), lines)
                self.assertTrue(unreadable[0].startswith(f'UNREADABLE_CHANGELOG {failing.subject} "cannot fetch '))
                self.assertIn("HTTP 504 Gateway Timeout", unreadable[0])
                listed = {line.split(" ")[1] for line in lines if line.startswith("CHANGELOG ")}
                self.assertEqual({c.subject for c in record.changelogs} - {failing.subject}, listed)
                self.assertIn(f"GONE {record.pages[1].url} 404", lines)
                text = summary.read_text(encoding="utf-8")
                reason = markdown_line(json.loads(unreadable[0].split(" ", 2)[2]))
                self.assertIn("HTTP 504 Gateway Timeout", reason)
                # The section comes first, under the summary's heading, set apart by blank lines.
                self.assertTrue(
                    text.startswith(
                        f"## Runtime changelogs and guidance pages\n\n\n### {failing.subject}: not read\n\n{reason}\n\n"
                    ),
                    text[:300],
                )

    def test_each_terms_line_counts_the_watched_terms_of_its_kind(self) -> None:
        lines = printed(watch.watch(REPOSITORY, StubFetcher(self.table()), 1.0, WATCHED))
        self.assertEqual(["TERMS flag 3", "TERMS variable 1", "TERMS path 1", "TERMS frontmatter 2"], lines[:4])

    def test_a_watch_that_cannot_run_prints_one_failed_line_and_exits_1(self) -> None:
        top = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (top / GUIDANCE_PATH).parent.mkdir(parents=True)
        (top / GUIDANCE_PATH).write_text("{", encoding="utf-8")
        with pytest.MonkeyPatch.context() as patch:
            printed: list[str] = []
            patch.setattr("builtins.print", lambda line: printed.append(line))
            code = watch.main([], fetcher=StubFetcher(self.table()), top=top)
        self.assertEqual(1, code)
        self.assertEqual(1, len(printed))
        self.assertTrue(printed[0].startswith("FAILED cannot read the guidance record"), printed)

    def test_samples_whose_provenance_cannot_be_read_stop_the_watch_before_it_fetches_anything(self) -> None:
        # The checkout's own files are read before the network, so a run that cannot read them fails at once.
        top = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (top / GUIDANCE_PATH).parent.mkdir(parents=True)
        (top / GUIDANCE_PATH).write_bytes((REPOSITORY / GUIDANCE_PATH).read_bytes())
        (top / PROVENANCE).parent.mkdir(parents=True)
        (top / PROVENANCE).write_text("{", encoding="utf-8")
        fetcher = StubFetcher(self.table())
        with pytest.MonkeyPatch.context() as patch:
            printed: list[str] = []
            patch.setattr("builtins.print", lambda line: printed.append(line))
            code = watch.main([], fetcher=fetcher, top=top)
        self.assertEqual(1, code, printed)
        self.assertEqual(1, len(printed), printed)
        self.assertTrue(printed[0].startswith(f"FAILED cannot read {PROVENANCE.as_posix()}: "), printed)
        self.assertEqual([], fetcher.requested)

    def test_a_checkout_whose_terms_cannot_be_read_stops_the_watch_before_it_fetches_anything(self) -> None:
        # The terms the checkout names depend on no changelog, so a file they are read from that cannot be read fails
        # the watch before any request, as the samples' provenance does.
        cases = {
            "tools/unreadable.py": (b"\xff\n", "FAILED cannot read tools/unreadable.py: "),
            "skills/broken/SKILL.md": (b"---\nname: broken\n", "FAILED cannot read the frontmatter of skills/broken/"),
        }
        for name, (content, line) in cases.items():
            with self.subTest(name):
                top = Path(self.enterContext(tempfile.TemporaryDirectory()))
                (top / GUIDANCE_PATH).parent.mkdir(parents=True)
                (top / GUIDANCE_PATH).write_bytes((REPOSITORY / GUIDANCE_PATH).read_bytes())
                shutil.copytree(REPOSITORY / PROVENANCE.parent, top / PROVENANCE.parent)
                (top / name).parent.mkdir(parents=True)
                (top / name).write_bytes(content)
                fetcher = StubFetcher(self.table())
                with pytest.MonkeyPatch.context() as patch:
                    printed: list[str] = []
                    patch.setattr("builtins.print", printed.append)
                    code = watch.main([], fetcher=fetcher, top=top)
                self.assertEqual(1, code, printed)
                self.assertEqual(1, len(printed), printed)
                self.assertTrue(printed[0].startswith(line), printed)
                self.assertEqual([], fetcher.requested)

    def test_github_releases_are_asked_for_thirty_a_page_which_the_api_answers_in_its_time(self) -> None:
        # A hundred of Codex's release bodies a page answered 504; thirty is GitHub's default page.
        record = watch.read_record(REPOSITORY)
        fetcher = StubFetcher(self.table())
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("builtins.print", lambda line: None)
            self.assertEqual(0, watch.main([], fetcher=fetcher, top=REPOSITORY))
        github = [changelog.url for changelog in record.changelogs if changelog.format != "markdown"]
        self.assertTrue(github)
        asked = [url for url in fetcher.requested if url.split("?", 1)[0] in github]
        self.assertTrue(asked)
        self.assertTrue(all("per_page=30&" in url for url in asked), asked)

    def test_a_record_naming_no_changelog_for_a_supported_runtime_cannot_run(self) -> None:
        top = Path(self.enterContext(tempfile.TemporaryDirectory()))
        record = json.loads((REPOSITORY / GUIDANCE_PATH).read_text(encoding="utf-8"))
        record["changelogs"] = [changelog for changelog in record["changelogs"] if changelog["subject"] != "codex"]
        (top / GUIDANCE_PATH).parent.mkdir(parents=True)
        (top / GUIDANCE_PATH).write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaises(watch.WatchError) as caught:
            watch.read_record(top)
        self.assertIn("names no changelog for codex", str(caught.exception))
        (top / GUIDANCE_PATH).write_text("{", encoding="utf-8")
        with self.assertRaises(watch.WatchError) as caught:
            watch.read_record(top)
        self.assertIn("cannot read the guidance record", str(caught.exception))


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1"])
def test_a_timeout_that_is_no_limit_is_a_usage_error(value: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        watch.main(["--timeout", value])
    assert exited.value.code == 2
    refusal = capsys.readouterr().err.splitlines()[-1]
    assert "argument --timeout: " in refusal
    assert refusal.endswith(f" seconds, not {value}")


class Parsed(Exception):
    """Raised in place of returning from parse_args, carrying the namespace it parsed, so main runs nothing after."""


def test_the_timeout_defaults_to_30_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    parse = argparse.ArgumentParser.parse_args

    def parsed(parser: argparse.ArgumentParser, *arguments: Any, **options: Any) -> None:
        raise Parsed(parse(parser, *arguments, **options))

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parsed)
    with pytest.raises(Parsed) as stopped:
        watch.main([])
    assert stopped.value.args[0].timeout == 30.0


def test_the_help_names_the_timeout_in_seconds(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        watch.main(["--help"])
    assert exited.value.code == 0
    assert "--timeout SECONDS" in " ".join(capsys.readouterr().out.split())


def test_the_python_files_never_list_a_fixtures_folder_and_refuse_another_folder_they_cannot_list(
    tmp_path: Path,
) -> None:
    (tmp_path / "tools" / "fixtures" / "deep").mkdir(parents=True)
    (tmp_path / "tools" / "fixtures" / "deep" / "fixture.py").write_text("", encoding="utf-8")
    (tmp_path / "tools" / "deep").mkdir()
    (tmp_path / "tools" / "deep" / "tool.py").write_text("", encoding="utf-8")
    with denied(tmp_path / "tools" / "fixtures" / "deep", stat=False):
        assert watch.python_files(tmp_path) == [tmp_path / "tools" / "deep" / "tool.py"]
    with denied(tmp_path / "tools" / "deep", stat=False), pytest.raises(PermissionError) as raised:
        watch.python_files(tmp_path)
    assert raised.value.filename == str(tmp_path / "tools" / "deep")


# The variable the workflow gives the watch's step the job's token in, as validation's workflow policy names it.
TOKEN = {"GH_TOKEN": "job-token"}


@pytest.mark.parametrize(
    ("url", "environment", "expected"),
    [
        ("https://api.github.com/repos/openai/codex/releases?per_page=30&page=1", TOKEN, "Bearer job-token"),
        ("https://API.GITHUB.COM/repos/openai/codex/releases", TOKEN, "Bearer job-token"),
        ("https://api.github.com/repos/openai/codex/releases", {}, None),
        ("https://api.github.com/repos/openai/codex/releases", {"GH_TOKEN": ""}, None),
        ("https://api.github.com/repos/openai/codex/releases", {"GITHUB_TOKEN": "other"}, None),
        ("http://api.github.com/repos/openai/codex/releases", TOKEN, None),
        ("https://api.github.com:8443/repos/openai/codex/releases", TOKEN, None),
        ("https://github.com/openai/codex/releases", TOKEN, None),
        ("https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md", TOKEN, None),
        ("https://api.github.com.example.com/repos", TOKEN, None),
        ("https://api.github.com@example.com/repos", TOKEN, None),
        ("https://docs.example.com/api.github.com", TOKEN, None),
    ],
)
def test_the_token_goes_to_github_s_api_over_https_alone(
    url: str, environment: dict[str, str], expected: str | None
) -> None:
    # A hosted runner's address shares the API's unauthenticated limit with every job on it, which failed a weekly run.
    assert watch.authorization(url, environment) == expected


def test_a_fetch_sends_the_token_to_the_api_and_never_on_to_a_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[urllib.request.Request] = []

    class Response(io.BytesIO):
        status = 200

        def geturl(self) -> str:
            return sent[-1].full_url

    def opened(request: urllib.request.Request, timeout: float) -> Response:
        sent.append(request)
        return Response(b"[]")

    monkeypatch.setenv("GH_TOKEN", "job-token")
    monkeypatch.setattr(urllib.request, "urlopen", opened)
    api = "https://api.github.com/repos/openai/codex/releases"
    assert watch.fetch(api, 5.0) == Fetched(200, api, b"[]")
    assert watch.fetch("https://github.com/openai/codex", 5.0).status == 200
    assert [request.get_header("Authorization") for request in sent] == ["Bearer job-token", None]
    redirected = urllib.request.HTTPRedirectHandler().redirect_request(
        sent[0], io.BytesIO(), 302, "Found", http.client.HTTPMessage(), "https://objects.example.com/releases"
    )
    assert redirected is not None
    assert redirected.get_header("Authorization") is None


@pytest.mark.parametrize("token", [pytest.param("job-token", id="token"), pytest.param("", id="no-token")])
@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://api.github.com:abc/repos/openai/codex/releases", id="api-port-not-a-number"),
        pytest.param("https://docs.example.com:abc/guide", id="port-not-a-number"),
        pytest.param("https://[::1/guide", id="unclosed-address"),
        pytest.param("docs.example.com/guide", id="no-scheme"),
    ],
)
def test_a_fetch_of_an_address_urllib_cannot_read_fails_as_unreadable_never_raises(
    url: str, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The Fetcher contract says a fetch never raises: one that did ended the run in a FAILED line, not UNREADABLE.
    def connected(*_: object, **__: object) -> None:
        raise AssertionError("the fetch reached the network")

    monkeypatch.setenv("GH_TOKEN", token)
    monkeypatch.setattr("socket.create_connection", connected)
    fetched = watch.fetch(url, 5.0)
    assert (fetched.status, fetched.url, fetched.body) == (0, url, b"")
    assert fetched.reason
    assert shown(watch.page_line(url, fetched)) == f"UNREADABLE {url} {quote(fetched.reason)}"


def test_a_response_cut_short_fails_as_unreadable_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    class Response(io.BytesIO):
        status = 200

        def geturl(self) -> str:
            return "https://docs.example.com/guide"

        @override
        def read(self, *_: object) -> bytes:
            raise http.client.IncompleteRead(b"par", 10)

    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout: Response())
    fetched = watch.fetch("https://docs.example.com/guide", 5.0)
    assert (fetched.status, fetched.reason) == (0, str(http.client.IncompleteRead(b"par", 10)))


def test_the_command_lines_are_built_in_a_folder_made_in_the_temporary_directory_private_folder_judged() -> None:
    # The builders write each runtime's signed-out home there. A TemporaryDirectory makes its folder with
    # tempfile.mkdtemp, which records the folder a second time.
    with recording_temporary_folders() as calls:
        watch.command_line_terms({})
    assert judged_folder_calls(calls, "runtime-changelogs-") == [True, True]
