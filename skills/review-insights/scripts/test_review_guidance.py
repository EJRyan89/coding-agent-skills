from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import link_destinations
import link_targets
import markdown_sections
import prose_paths
import review_guidance as rg
import review_synthesis as rs
import text_lines
from git_client import GitClient
from review_config import load_config, write_config
from review_records import ReviewRecord
from test_permission_denial import makes_file_links
from test_review_insights import InsightFixture
from test_review_io import bytes_read, status_of_one_byte
from test_steps_in_proportion import assert_steps_alike, derived_bound
from test_text_reading import LINE_HELPERS, assert_reads_per_character

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

CONVENTIONS = """# Conventions

Flag every public async method that takes no CancellationToken as MUST_FIX.

- Each public API change needs a changelog entry under the Unreleased heading.
- Request changes when 3 or more SHOULD_FIX findings remain open on the pull request.
- See [the checklist](checklist.md) and [the style guide](../style/guide.md).

```csharp
// Flag every public async method that takes no CancellationToken as SUGGESTION.
```
"""
CHECKLIST = """# Checklist

| Rule | Severity |
| --- | --- |
| Flag every public async method that takes no CancellationToken | SUGGESTION |

1. Flag every public async method that takes no CancellationToken as a
   SUGGESTION.
2. Each public API change needs a changelog entry under the Unreleased heading.
3. Request changes when 5 or more SHOULD_FIX findings remain open on the pull request.
4. Prefer `docs/severity.md` for the severity model.
"""
CODE = "print('check')\n"
REVIEWED = datetime(2026, 1, 1, tzinfo=UTC)
# The conventions as a later reviewer was given them: the async rule lowered to SUGGESTION.
CONVENTIONS_LOWERED = CONVENTIONS.replace("CancellationToken as MUST_FIX", "CancellationToken as SUGGESTION", 1)


# Why a guidance file the reader is refused when it opens it is not read.
DENIED = "the entry cannot be read: Permission denied"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def reviewed(name: str, stamp: str, files: dict[str, str], commit: str | None = None) -> ReviewRecord:
    """The parts of a record the guidance reader uses: a repository-scoped reviewer built from `files`, typed as the
    validated record the reader takes, of which it reads no other field."""
    adapter = {
        "name": name,
        "scope": "repository",
        "source_commit": commit,
        "source_hashes": {path: digest(text) for path, text in files.items()},
    }
    return cast(ReviewRecord, {"repository": "owner/repo", "review": {"reviewed_at": stamp, "adapter": adapter}})


class RuleTests(unittest.TestCase):
    def test_rules_come_from_list_items_and_paragraphs_never_headings_tables_or_code(self) -> None:
        found = [(rule.line, rule.text) for rule in rg.rules("checklist.md", CHECKLIST)]
        self.assertEqual(
            [
                (7, "Flag every public async method that takes no CancellationToken as a SUGGESTION."),
                (9, "Each public API change needs a changelog entry under the Unreleased heading."),
                (10, "Request changes when 5 or more SHOULD_FIX findings remain open on the pull request."),
                (11, "Prefer `docs/severity.md` for the severity model."),
            ],
            found,
        )
        conventions = [rule.text for rule in rg.rules("conventions.md", CONVENTIONS)]
        self.assertFalse(any("SUGGESTION" in text for text in conventions), "a fenced line is no rule")

    def test_a_list_item_is_read_as_markdown_reads_one_and_any_other_line_as_prose(self) -> None:
        # CommonMark's ordered list marker is one to nine ASCII digits and `.` or `)`, and a space or a tab separates a
        # marker from its text. A line Markdown shows as prose continues the paragraph above it, so its rule starts
        # on that paragraph's line; a list item starts its own. Below a paragraph, only a bullet or an ordered item
        # numbered 1 starts a list; after a blank line, or below another item, any marker does.
        paragraph = "Keep every function short and focused."
        item = "Return early from each nested helper function."
        for marker, line in [
            ("1. ", 2),
            ("1)\t", 2),
            ("  - ", 2),
            ("123456789. ", 1),  # numbered other than 1, so the paragraph continues
            ("7)\t", 1),
            ("    - ", 1),  # four columns of indentation make the line the paragraph's continuation
            ("\t- ", 1),
            (f"{chr(0x663)}. ", 1),  # an Arabic-Indic digit
            ("1234567890. ", 1),  # ten digits
            (f"1.{chr(0xA0)}", 1),  # a no-break space
            (f"{chr(0x2003)}1. ", 1),  # an em space before the marker
        ]:
            with self.subTest(marker=marker):
                found = [(rule.line, rule.text) for rule in rg.rules("guide.md", f"{paragraph}\n{marker}{item}\n")]
                self.assertEqual(line, found[-1][0])
                self.assertTrue(found[-1][1].endswith(item), found[-1][1])
        for text, line in [
            (f"{paragraph}\n\n123456789. {item}\n", 3),
            (f"1. {paragraph}\n7) {item}\n", 2),
        ]:
            with self.subTest(text=text):
                self.assertEqual((line, item), [(rule.line, rule.text) for rule in rg.rules("guide.md", text)][-1])

    def test_a_blockquote_or_a_thematic_break_after_a_list_item_ends_its_statement(self) -> None:
        # GitHub renders a quote or a break that starts at the list's indentation after the item, never in its text.
        item = "Return early from each nested helper function."
        quote = "Prefer one queue for every retried request."
        for text, expected in (
            (f"- {item}\n> {quote}\n> And drain it.\n", [(1, item), (2, f"> {quote} > And drain it.")]),
            (f"- {item}\n> {quote}\nlazy text\n", [(1, item), (2, f"> {quote} lazy text")]),
            (f"- {item}\n---\n{quote}\n", [(1, item), (3, quote)]),
            (f"- {item}\n***\n", [(1, item)]),
            (f"- {item}\nlazy text\n", [(1, f"{item} lazy text")]),
        ):
            with self.subTest(text=text):
                self.assertEqual(expected, rg._statements(text))

    def test_only_spaces_and_tabs_are_markdown_whitespace_in_blank_lines_headings_and_fences(self) -> None:
        paragraph = "Keep every function short and focused."
        item = "Return early from each nested helper function."
        nbsp, em = chr(0xA0), chr(0x2003)
        # A line of no-break spaces is text, so the paragraph goes on through it.
        self.assertEqual({1}, {rule.line for rule in rg.rules("guide.md", f"{paragraph}\n{nbsp}\n{item}\n")})
        # An em space before `#` or a fence's backticks makes the line prose, neither a heading nor a fence.
        self.assertEqual(
            [(1, f"# {item}")], [(rule.line, rule.text) for rule in rg.rules("guide.md", f"{em}# {item}\n")]
        )
        self.assertEqual([1, 5], [rule.line for rule in rg.rules("guide.md", f"{paragraph}\n\n{em}```\n\n{item}\n")])

    def test_fences_are_read_as_find_fences_reads_them(self) -> None:
        # A closing fence takes no info string, so a fence line with one inside a fence is body, and the statement
        # after the fence's real close is read; a fence a blockquote or a list item holds is still code.
        outside = "Keep every public method documented with an example."
        for text, line in (
            (f"```\ninside the first fence\n``` text\nstill inside the fence\n```\n{outside}\n", 6),
            (f"~~~~\ninside the first fence\n~~~\nstill inside the fence\n~~~~\n{outside}\n", 6),
            (f"> ```\n> a fenced statement in a blockquote\n> ```\n\n{outside}\n", 5),
            (f"- ```\n  a fenced statement in a list item\n  ```\n\n{outside}\n", 5),
        ):
            with self.subTest(text=text):
                self.assertEqual([(line, outside)], [(rule.line, rule.text) for rule in rg.rules("guide.md", text)])
        # A heading and a table row are no statement, however many words they hold.
        text = (
            f"# Keep every public method documented with examples\n| Keep every row short and readable |\n{outside}\n"
        )
        self.assertEqual([(3, outside)], [(rule.line, rule.text) for rule in rg.rules("guide.md", text)])

    def test_a_hashtag_line_is_statement_text_where_github_renders_it_as_text(self) -> None:
        # `#` opens an ATX heading only before a space, a tab, or the line's end, so `#flaky` is no heading: after a
        # paragraph's text it continues the statement, and after a blank line it opens one.
        first = "Tag every flaky test so the nightly run can find it."
        second = "#flaky marks such a test, and the runner retries it once."
        self.assertEqual([(1, f"{first} {second}")], rg._statements(f"{first}\n{second}\n"))
        self.assertEqual([(1, first), (3, second)], rg._statements(f"{first}\n\n{second}\n"))
        self.assertEqual(
            [(1, f"{first} {second}")],
            [(rule.line, rule.text) for rule in rg.rules("guide.md", f"{first}\n{second}\n")],
        )

    def test_statements_split_as_every_markdown_block_reader_splits_them(self) -> None:
        # The documents every reader of Markdown's blocks splits alike, through markdown_sections' `blocks`; a list
        # item's marker is left out, and indented code is no statement.
        for text, expected in (
            ("Text.\n> quoted\n", [(1, "Text."), (2, "> quoted")]),
            ("Text.\n***\nMore.\n", [(1, "Text."), (3, "More.")]),
            ("Text.\n1. first\n", [(1, "Text."), (2, "first")]),
            ("Text.\n2. second\n", [(1, "Text. 2. second")]),
            ("Text.\n\n    code\n", [(1, "Text.")]),
            ("1. Run it.\n\n   It prints.\n2. Then stop.\n", [(1, "Run it."), (3, "It prints."), (4, "Then stop.")]),
        ):
            with self.subTest(text=text):
                self.assertEqual(expected, rg._statements(text))

    def test_a_heading_shaped_line_past_the_block_indentation_continues_the_statement(self) -> None:
        # Past MAX_BLOCK_INDENT columns, from the document's margin or a list item's content, `#` and `|` are text.
        for text, expected in (
            ("Text.\n    # deep\n", [(1, "Text. # deep")]),
            ("Text.\n    | deep |\n", [(1, "Text. | deep |")]),
            ("- An item.\n      # deep\n", [(1, "An item. # deep")]),
            ("- An item.\n  # Heading\nAfter.\n", [(1, "An item."), (3, "After.")]),
        ):
            with self.subTest(text=text):
                self.assertEqual(expected, rg._statements(text))

    def test_a_link_destination_is_read_as_commonmark_reads_one(self) -> None:
        self.assertEqual({1: ["docs/x.md"]}, rg._markdown_links(["see [x]( docs/x.md#part\t)"])[0])
        self.assertEqual({1: [f"{chr(0xA0)}docs/x.md"]}, rg._markdown_links([f"see [x]({chr(0xA0)}docs/x.md)"])[0])
        self.assertEqual({}, rg._markdown_links(["see [x](docs/a b.md)"])[0])

    def test_a_planted_contradiction_is_a_conflict_naming_what_differs(self) -> None:
        first, second = rg.rules("a.md", CONVENTIONS)[0], rg.rules("b.md", CHECKLIST)[0]
        candidate: Mapping[str, object] = rg.compare(first, second) or {}
        self.assertEqual(
            ("conflict", ["must_fix", "suggestion"], ["a.md", "b.md"], [3, 7]),
            (candidate.get("relation"), candidate.get("differs"), candidate.get("paths"), candidate.get("lines")),
        )

    def test_a_planted_duplicate_is_a_duplicate_and_a_changed_number_a_conflict(self) -> None:
        conventions, checklist = rg.rules("a.md", CONVENTIONS), rg.rules("b.md", CHECKLIST)
        duplicate = rg.compare(conventions[1], checklist[1])
        threshold = rg.compare(conventions[2], checklist[2])
        found: list[Mapping[str, object]] = [duplicate or {}, threshold or {}]
        self.assertEqual(
            [("duplicate", 1.0, []), ("conflict", 1.0, ["3", "5"])],
            [(item["relation"], item["similarity"], item["differs"]) for item in found],
        )
        self.assertIsNone(rg.compare(conventions[0], checklist[1]), "unrelated rules make no candidate")


def generated(tag: str, planted: str) -> str:
    """A guidance file of list items near READ_BYTES, each rule's words its own but two every rule shares, and one
    planted rule."""
    lines = [f"- {planted}"]
    while sum(map(len, lines)) < rg.READ_BYTES - 200:
        index = len(lines)
        lines.append(f"- Reviewers check {' '.join(f'{tag}{index}{letter}' for letter in 'abcde')} handling.")
    return "\n".join(lines) + "\n"


class OverlapBoundTests(unittest.TestCase):
    """The overlap search stays bounded however large the guidance files it reads."""

    def counted(self, limit: int) -> mock.Mock:
        """A stand-in for `compare` that fails once it has been called more than `limit` times."""
        real = rg.compare

        def compare(first: rg.Rule, second: rg.Rule) -> rg.OverlapCandidate | None:
            if stand_in.call_count > limit:
                raise AssertionError(f"compared more than {limit} rule pairs")
            return real(first, second)

        stand_in = mock.Mock(side_effect=compare)
        return stand_in

    def test_two_files_near_the_read_limit_compare_only_rules_that_share_their_rarer_words(self) -> None:
        texts = {
            ("docs/a.md", "1"): generated("a", "Reviewers must flag unchecked inputs in request handlers."),
            ("docs/b.md", "2"): generated("b", "Reviewers should flag unchecked inputs in request handlers."),
        }
        compare = self.counted(100)
        with mock.patch.object(rg, "compare", compare):
            found, stopped = rg.overlaps("owner/repo", texts, {})
        self.assertEqual(
            [("conflict", [1, 1], ["must", "should"])], [(i["relation"], i["lines"], i["differs"]) for i in found]
        )
        self.assertFalse(stopped)
        self.assertGreater(len(rg.rules("docs/a.md", texts["docs/a.md", "1"])), 10_000, "the files hold many rules")

    def test_files_of_near_identical_rules_compare_at_most_the_budget(self) -> None:
        rule = "- Reviewers flag unchecked inputs in request handlers.\n"
        texts = {("docs/a.md", "1"): rule * 300, ("docs/b.md", "2"): rule * 300}
        compare = self.counted(1_000)
        with mock.patch.object(rg, "CANDIDATE_BUDGET", 1_000), mock.patch.object(rg, "compare", compare):
            found, stopped = rg.overlaps("owner/repo", texts, {})
        self.assertLessEqual(compare.call_count, 1_000)
        self.assertTrue(found and {"duplicate"} == {item["relation"] for item in found})
        self.assertTrue(stopped, "pairs were left to compare")

    def test_a_search_that_compares_every_pair_has_not_stopped_however_often_it_met_them(self) -> None:
        # One rule in each file, which share several of their rarest words, so the search meets the pair through each.
        # It compares the pair once: a budget of one pair leaves none uncompared, and none stops with it left.
        texts = {
            ("docs/a.md", "1"): "- Reviewers flag unchecked inputs in request handlers.\n",
            ("docs/b.md", "2"): "- Reviewers flag unchecked inputs in request handlers.\n",
        }
        by_version = [(key, rg.rules(key[0], text)) for key, text in texts.items()]
        self.assertGreater(len(rg._prefix(by_version[0][1][0], self.order(texts))), 1, "the pair is met more than once")
        self.assertEqual(1, len(list(rg._visits(by_version, self.order(texts)))))
        for budget, expected in ((1, False), (0, True)):
            with self.subTest(budget=budget), mock.patch.object(rg, "CANDIDATE_BUDGET", budget):
                found, stopped = rg.overlaps("owner/repo", texts, {})
                self.assertEqual((expected, budget), (stopped, len(found)))

    def order(self, texts: dict[tuple[str, str], str]) -> dict[str, tuple[int, str]]:
        """The rarest-first order overlaps gives the words of these texts' rules."""
        frequency = Counter(
            word for key, text in texts.items() for rule in rg.rules(key[0], text) for word in rule.words
        )
        return {word: (count, word) for word, count in frequency.items()}


class ReadTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.checkout = Path(temporary.name) / "checkout with spaces"
        (self.checkout / "docs").mkdir(parents=True)
        self.files = {"docs/conventions.md": CONVENTIONS, "docs/checklist.md": CHECKLIST, "scripts/check.py": CODE}
        for path, text in self.files.items():
            (self.checkout / path).parent.mkdir(parents=True, exist_ok=True)
            (self.checkout / path).write_text(text, encoding="utf-8", newline="\n")
        self.records = {
            Path("a.json"): reviewed("security", "2026-01-02T00:00:00+00:00", self.files),
            Path("b.json"): reviewed("style", "2026-01-03T00:00:00+00:00", {"docs/conventions.md": CONVENTIONS}),
        }

    def read(self, checkouts: dict[str, Path] | None = None) -> rg.Guidance:
        return rg.read_guidance(
            ["owner/repo"], self.records, {"owner/repo": self.checkout} if checkouts is None else checkouts
        )

    def test_a_reviewer_read_from_another_checkout_supplies_none_of_the_repository_s_guidance(self) -> None:
        # The checkout holds docs/conventions.md, but the later record read it from a reviewer root, another
        # checkout the repository cannot change; it still stands as the reviewer's latest, so the earlier record's
        # files are not taken for the reviewer's current guidance.
        outside = reviewed("style", "2026-01-04T00:00:00+00:00", {"docs/conventions.md": CONVENTIONS}, "c" * 40)
        outside["review"]["adapter"].update({"source": "reviewer-root", "source_root": "/src/conventions"})
        self.records[Path("c.json")] = outside
        self.assertEqual(
            {"owner/repo": {"security": sorted(self.files), "style": []}},
            {
                repository: {name: sorted(source.hashes) for name, source in by_name.items()}
                for repository, by_name in rg.reviewer_sources(["owner/repo"], self.records).items()
            },
        )
        self.assertEqual({"owner/repo": sorted(self.files)}, rg.guidance_files(["owner/repo"], self.records))
        del self.records[Path("a.json")]
        guidance = self.read()
        self.assertEqual({"owner/repo": []}, guidance.files)
        self.assertEqual([], guidance.lines)

    def test_each_repository_s_candidates_and_stopped_search_are_kept_beside_the_others(self) -> None:
        # Two repositories with the same guidance: the second's search adds to the first's, never replaces it.
        both: dict[Path, ReviewRecord] = {
            **self.records,
            **{Path(f"other-{path}"): {**record, "repository": "owner/other"} for path, record in self.records.items()},
        }
        checkouts = {"owner/other": self.checkout, "owner/repo": self.checkout}
        alone = rg.read_guidance(["owner/repo"], self.records, {"owner/repo": self.checkout})
        self.assertTrue(alone.overlaps)
        guidance = rg.read_guidance(["owner/other", "owner/repo"], both, checkouts)
        self.assertEqual(
            {"owner/other": len(alone.overlaps), "owner/repo": len(alone.overlaps)},
            dict(Counter(item["repository"] for item in guidance.overlaps)),
        )
        self.assertEqual([], guidance.stopped)
        with mock.patch.object(rg, "CANDIDATE_BUDGET", 1):
            stopped = rg.read_guidance(["owner/other", "owner/repo"], both, checkouts)
        self.assertEqual(["owner/other", "owner/repo"], stopped.stopped)

    def read_at(self, commit: str) -> rg.Guidance:
        """The guidance of reviewers whose records were built at `commit`."""
        self.records = {
            path: reviewed(
                record["review"]["adapter"]["name"],
                record["review"]["reviewed_at"],
                {name: self.files[name] for name in record["review"]["adapter"]["source_hashes"]},
                commit,
            )
            for path, record in self.records.items()
        }
        return self.read()

    def statuses(self, guidance: rg.Guidance) -> dict[str, tuple[str, str, bool]]:
        return {line["path"]: (line["role"], line["status"], line["content"] is not None) for line in guidance.lines}

    def test_prose_whose_hash_matches_is_included_and_code_is_listed_by_path(self) -> None:
        guidance = self.read()
        self.assertEqual(
            {
                "docs/checklist.md": ("prose", "included", True),
                "docs/conventions.md": ("prose", "included", True),
                "scripts/check.py": ("code", "listed", False),
            },
            self.statuses(guidance),
        )
        lines = {line["path"]: line for line in guidance.lines}
        self.assertEqual(["security", "style"], lines["docs/conventions.md"]["reviewers"])
        self.assertEqual(CONVENTIONS, lines["docs/conventions.md"]["content"])
        self.assertEqual({"owner/repo": sorted(self.files)}, guidance.files)

    def test_a_changed_file_or_a_missing_checkout_gives_no_text(self) -> None:
        (self.checkout / "docs" / "checklist.md").write_text(CHECKLIST + "\nA new rule.\n", encoding="utf-8")
        self.assertEqual(("prose", "unavailable", False), self.statuses(self.read())["docs/checklist.md"])
        nothing = self.read({})
        self.assertEqual({"unavailable", "listed"}, {status for _, status, _ in self.statuses(nothing).values()})
        self.assertEqual(([], []), (nothing.overlaps, nothing.unsupplied))

    def test_the_size_caps_list_a_file_by_path_but_still_compare_its_rules(self) -> None:
        with mock.patch.object(rg, "FILE_CHARS", len(CHECKLIST) - 1):
            self.assertEqual(("prose", "too-large", False), self.statuses(self.read())["docs/checklist.md"])
        with mock.patch.object(rg, "TOTAL_CHARS", len(CHECKLIST) + 1):
            guidance = self.read()
        self.assertEqual(
            [("prose", "included", True), ("prose", "over-budget", False)],
            [self.statuses(guidance)[path] for path in ("docs/checklist.md", "docs/conventions.md")],
        )
        self.assertEqual(3, len(guidance.overlaps), "a file past the budget is still compared")

    def test_overlaps_rank_conflicts_first_and_name_the_reviewers_given_both_files(self) -> None:
        guidance = self.read()
        self.assertEqual(
            [
                ("conflict", ["docs/checklist.md", "docs/conventions.md"], [7, 3], ["security"]),
                ("conflict", ["docs/checklist.md", "docs/conventions.md"], [10, 6], ["security"]),
                ("duplicate", ["docs/checklist.md", "docs/conventions.md"], [9, 5], ["security"]),
            ],
            [(item["relation"], item["paths"], item["lines"], item["reviewers"]) for item in guidance.overlaps],
        )

    def test_a_markdown_file_a_reviewer_is_not_given_is_unsupplied(self) -> None:
        self.assertEqual(
            [
                ("security", "docs/checklist.md", 11, "docs/severity.md"),
                ("security", "docs/conventions.md", 7, "style/guide.md"),
                ("style", "docs/conventions.md", 7, "docs/checklist.md"),
                ("style", "docs/conventions.md", 7, "style/guide.md"),
            ],
            [(item["reviewer"], item["path"], item["line"], item["reference"]) for item in self.read().unsupplied],
        )

    def test_a_file_changed_since_the_review_is_read_at_the_reviewer_commit(self) -> None:
        git = GitClient()
        git.output(["init", "--quiet"], directory=self.checkout)
        git.output(["add", "."], directory=self.checkout)
        git.output(["commit", "--quiet", "-m", "Guidance"], directory=self.checkout)
        commit = git.output(["rev-parse", "HEAD"], directory=self.checkout).strip()
        path = self.checkout / "docs" / "checklist.md"
        path.write_text("Rewritten since.\n", encoding="utf-8")
        self.assertNotEqual(digest(CHECKLIST), rg.read_working_copy(self.checkout, "docs/checklist.md").digest)
        content = rg.read_committed(self.checkout, commit, "docs/checklist.md", digest(CHECKLIST))
        self.assertEqual(CHECKLIST.encode("utf-8"), content)
        self.assertIsNone(rg.read_committed(self.checkout, None, "docs/checklist.md", digest(CHECKLIST)))
        self.assertIsNone(rg.read_committed(self.checkout, commit, "docs/checklist.md", "0" * 64))
        self.assertEqual("included", self.statuses(self.read_at(commit))["docs/checklist.md"][1])

    def test_a_version_git_cannot_read_is_named_not_taken_for_one_not_at_its_commit(self) -> None:
        git = GitClient()
        git.output(["init", "--quiet"], directory=self.checkout)
        git.output(["add", "."], directory=self.checkout)
        git.output(["commit", "--quiet", "-m", "Guidance"], directory=self.checkout)
        commit = git.output(["rev-parse", "HEAD"], directory=self.checkout).strip()
        self.assertIsNone(rg.read_committed(self.checkout, "f" * 40, "docs/checklist.md", digest(CHECKLIST)))
        self.assertIsNone(rg.read_committed(self.checkout, commit, "docs/missing.md", digest(CHECKLIST)))
        (self.checkout / ".git" / "config").write_text("[core\nbogus\n", encoding="utf-8")
        with self.assertRaises(rg.GuidanceError) as context:
            rg.read_committed(self.checkout, commit, "docs/checklist.md", digest(CHECKLIST))
        self.assertTrue(
            str(context.exception).startswith(
                f"git could not read docs/checklist.md at {commit} in {self.checkout.as_posix()}: "
            ),
            context.exception,
        )
        self.assertIn("bad config line 1", str(context.exception))

    def test_a_committed_copy_of_exactly_the_read_bound_is_read_and_one_byte_more_is_not(self) -> None:
        git = GitClient()
        git.output(["init", "--quiet"], directory=self.checkout)
        git.output(["add", "."], directory=self.checkout)
        git.output(["commit", "--quiet", "-m", "Guidance"], directory=self.checkout)
        commit = git.output(["rev-parse", "HEAD"], directory=self.checkout).strip()
        size = len(CHECKLIST.encode("utf-8"))
        with mock.patch.object(rg, "READ_BYTES", size):
            self.assertEqual(
                CHECKLIST.encode("utf-8"),
                rg.read_committed(self.checkout, commit, "docs/checklist.md", digest(CHECKLIST)),
            )
        with mock.patch.object(rg, "READ_BYTES", size - 1):
            self.assertIsNone(rg.read_committed(self.checkout, commit, "docs/checklist.md", digest(CHECKLIST)))

    def test_a_path_that_leaves_the_checkout_is_never_read(self) -> None:
        outside = self.checkout.parent / "outside.md"
        outside.write_text(CHECKLIST, encoding="utf-8", newline="\n")
        for path in ("../outside.md", str(outside).replace("\\", "/")):
            with self.subTest(path):
                self.assertEqual(rg.WorkingCopy(None), rg.read_working_copy(self.checkout, path))
                self.assertIsNone(rg.read_committed(self.checkout, "f" * 40, path, digest(CHECKLIST)))

    def test_a_working_copy_of_exactly_the_read_bound_is_read_and_one_byte_more_is_not(self) -> None:
        path = self.checkout / "docs" / "checklist.md"
        with mock.patch.object(rg, "READ_BYTES", path.stat().st_size):
            self.assertEqual(digest(CHECKLIST), rg.read_working_copy(self.checkout, "docs/checklist.md").digest)
        with mock.patch.object(rg, "READ_BYTES", path.stat().st_size - 1):
            self.assertIsNone(rg.read_working_copy(self.checkout, "docs/checklist.md").digest)

    def test_a_working_copy_that_grows_past_the_read_bound_after_its_size_is_checked_is_not_read(self) -> None:
        # The bound holds on the bytes read, not on a status taken before the read, which a writer can outgrow.
        path = self.checkout / "docs" / "checklist.md"
        size = path.stat().st_size
        with mock.patch.object(rg, "READ_BYTES", size), status_of_one_byte(path.resolve()):
            self.assertEqual(digest(CHECKLIST), rg.read_working_copy(self.checkout, "docs/checklist.md").digest)
            path.write_bytes(CHECKLIST.encode("utf-8") + b"\n")
            self.assertIsNone(rg.read_working_copy(self.checkout, "docs/checklist.md").digest)

    def test_a_working_copy_over_the_read_bound_is_read_to_one_byte_past_it_and_no_further(self) -> None:
        # The bound is the read's own, so a file much larger than it, whose status understates it, is not read whole.
        path = self.checkout / "docs" / "checklist.md"
        path.write_bytes(b"a" * 4096)
        with (
            mock.patch.object(rg, "READ_BYTES", 16),
            status_of_one_byte(path.resolve()),
            bytes_read(path.resolve()) as sizes,
        ):
            self.assertIsNone(rg.read_working_copy(self.checkout, "docs/checklist.md").digest)
        self.assertEqual([17], sizes)

    def test_a_path_reached_through_a_link_is_never_read_even_when_the_link_stays_inside(self) -> None:
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside)
        (outside / "checklist.md").write_text(CHECKLIST, encoding="utf-8", newline="\n")
        for name, target, reason in (
            ("leaving", outside, rg.LINK_ON_PATH),
            (
                "staying",
                self.checkout / "docs",
                "a symbolic link or junction lies on the entry's path, which is never followed",
            ),
        ):
            link(target, self.checkout / name)
            with self.subTest(name):
                self.assertEqual(
                    rg.WorkingCopy(None, unreadable=reason), rg.read_working_copy(self.checkout, f"{name}/checklist.md")
                )
        self.assertEqual(digest(CHECKLIST), rg.read_working_copy(self.checkout, "docs/checklist.md").digest)
        self.assertEqual(
            rg.WorkingCopy(None), rg.read_working_copy(self.checkout, "docs/absent.md"), "no file, no reason"
        )

    def test_a_link_leading_out_of_the_checkout_is_never_followed_to_judge_it(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: the reader judges the link from its own metadata,
        # so nothing it leads to outside the checkout is looked at, where resolving the path used to follow it there.
        # The outside folder lies one level down in a temporary folder of its own, so it is no entry of any folder the
        # reader asks how it compares names, which may look up any one entry there by its own metadata.
        container = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, container)
        outside = container / "outside"
        outside.mkdir()
        (outside / "checklist.md").write_text(CHECKLIST, encoding="utf-8", newline="\n")
        link(outside, self.checkout / "leaving")
        looked: list[str] = []
        real_lstat, real_stat = os.lstat, os.stat
        far = tuple({os.path.normcase(place).casefold() for place in (outside, os.path.realpath(outside))})

        def recorded(real: Callable[..., os.stat_result]) -> Callable[..., os.stat_result]:
            def look(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
                if os.path.normcase(path).casefold().startswith(far):
                    looked.append(os.fspath(path))
                return real(path, *args, **kwargs)

            return look

        with mock.patch("os.lstat", recorded(real_lstat)), mock.patch("os.stat", recorded(real_stat)):
            copy = rg.read_working_copy(self.checkout, "leaving/checklist.md")
        self.assertEqual([], looked, "nothing outside the checkout is looked at")
        self.assertEqual(rg.WorkingCopy(None, unreadable=rg.LINK_ON_PATH), copy)

    @LINKABLE
    def test_a_guidance_file_that_is_a_link_out_of_the_checkout_is_never_read(self) -> None:
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside)
        (outside / "checklist.md").write_text(CHECKLIST, encoding="utf-8", newline="\n")
        target = self.checkout / "docs" / "checklist.md"
        target.unlink()
        target.symlink_to(outside / "checklist.md")
        self.assertEqual(
            rg.WorkingCopy(None, unreadable=rg.LINK_ON_PATH), rg.read_working_copy(self.checkout, "docs/checklist.md")
        )

    def test_a_guidance_path_that_is_no_regular_file_is_never_opened(self) -> None:
        # The reader reads a regular file only, so a folder, a pipe, or a device in a guidance file's place is not read.
        target = self.checkout / "docs" / "checklist.md"
        target.unlink()
        target.mkdir()
        with mock.patch.object(Path, "open", side_effect=AssertionError("opened")):
            self.assertEqual(rg.WorkingCopy(None), rg.read_working_copy(self.checkout, "docs/checklist.md"))

    def test_a_guidance_file_reached_through_a_link_inside_the_checkout_is_named_not_dropped(self) -> None:
        # As a CLAUDE.md that links to AGENTS.md is: the link is never followed, so the report names the file.
        (self.checkout / "docs").rename(self.checkout / "guides")
        link(self.checkout / "guides", self.checkout / "docs")
        guidance = self.read()
        self.assertEqual(
            {
                "docs/checklist.md": ("prose", "unavailable", False),
                "docs/conventions.md": ("prose", "unavailable", False),
                "scripts/check.py": ("code", "listed", False),
            },
            self.statuses(guidance),
        )
        reason = "a symbolic link or junction lies on the entry's path, which is never followed"
        self.assertEqual(
            [
                f"GUIDANCE_UNREADABLE owner/repo docs/checklist.md fallback=none {reason}",
                f"GUIDANCE_UNREADABLE owner/repo docs/conventions.md fallback=none {reason}",
            ],
            guidance.unreadable,
        )

    def test_a_working_copy_whose_stat_fails_is_unreadable_never_no_file(self) -> None:
        # Its link state reads, so the stat through it is the one that fails, and is_file answers False for it, as
        # Python 3.14 and later do.
        target = self.checkout.resolve() / "docs" / "checklist.md"
        real_stat, real_is_file = Path.stat, Path.is_file

        def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == target and follow_symlinks:
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return real_stat(path, follow_symlinks=follow_symlinks)

        def is_file(path: Path, *rest: Any, **options: Any) -> bool:
            return False if path == target else real_is_file(path, *rest, **options)

        with mock.patch.object(Path, "stat", stat), mock.patch.object(Path, "is_file", is_file):
            copy = rg.read_working_copy(self.checkout, "docs/checklist.md")
        self.assertEqual(rg.WorkingCopy(None, None, "PermissionError: Permission denied"), copy)
        (self.checkout / "docs" / "folder.md").mkdir()
        self.assertEqual(rg.WorkingCopy(None), rg.read_working_copy(self.checkout, "docs/folder.md"))

    def test_an_unreadable_working_copy_falls_back_to_the_commit_and_says_why(self) -> None:
        git = GitClient()
        git.output(["init", "--quiet"], directory=self.checkout)
        git.output(["add", "."], directory=self.checkout)
        git.output(["commit", "--quiet", "-m", "Guidance"], directory=self.checkout)
        commit = git.output(["rev-parse", "HEAD"], directory=self.checkout).strip()
        with unreadable("checklist.md"):
            copy = rg.read_working_copy(self.checkout, "docs/checklist.md")
            guidance = self.read_at(commit)
        self.assertEqual(rg.WorkingCopy(None, None, "the entry cannot be read: Permission denied"), copy)
        self.assertEqual("included", self.statuses(guidance)["docs/checklist.md"][1])
        self.assertEqual(
            [f"GUIDANCE_UNREADABLE owner/repo docs/checklist.md fallback=commit {DENIED}"],
            guidance.unreadable,
        )

    def test_any_os_error_while_checking_the_working_copy_is_named_not_raised(self) -> None:
        cases: dict[str, tuple[dict[str, OSError | bool], str]] = {
            "stat": (
                {"stat": OSError(errno.EIO, "Input/output error")},
                "OSError: Input/output error",
            ),
            # The file goes between the check and the read.
            "open": (
                {"open": FileNotFoundError(errno.ENOENT, "No such file or directory")},
                "the entry cannot be read: No such file or directory",
            ),
        }
        for name, (failures, reason) in cases.items():
            with self.subTest(name), failing("checklist.md", failures):
                self.assertEqual(
                    rg.WorkingCopy(None, None, reason), rg.read_working_copy(self.checkout, "docs/checklist.md")
                )
                self.assertEqual(
                    [f"GUIDANCE_UNREADABLE owner/repo docs/checklist.md fallback=none {reason}"],
                    self.read().unreadable,
                )

    def test_a_version_is_read_at_an_older_pinning_commit_when_the_newest_lacks_its_bytes(self) -> None:
        git = GitClient()
        git.output(["init", "--quiet"], directory=self.checkout)
        git.output(["add", "."], directory=self.checkout)
        git.output(["commit", "--quiet", "-m", "Guidance"], directory=self.checkout)
        older = git.output(["rev-parse", "HEAD"], directory=self.checkout).strip()
        (self.checkout / "docs" / "checklist.md").write_text("Rewritten since.\n", encoding="utf-8")
        git.output(["commit", "--quiet", "-am", "Rewrite"], directory=self.checkout)
        newer = git.output(["rev-parse", "HEAD"], directory=self.checkout).strip()
        self.records = {
            Path("a.json"): reviewed("security", "2026-01-02T00:00:00+00:00", {"docs/checklist.md": CHECKLIST}, older),
            Path("b.json"): reviewed("style", "2026-01-03T00:00:00+00:00", {"docs/checklist.md": CHECKLIST}, newer),
        }
        guidance = self.read()
        self.assertEqual(
            [(["security", "style"], "included", CHECKLIST)],
            [(line["reviewers"], line["status"], line["content"]) for line in guidance.lines],
        )

    def test_a_reference_in_one_version_only_is_unsupplied_to_the_reviewer_given_that_version(self) -> None:
        linked = CONVENTIONS + "\nRead [the glossary](glossary.md) before the rules.\n"
        self.records = {
            Path("a.json"): reviewed(
                "security",
                "2026-01-02T00:00:00+00:00",
                {"docs/conventions.md": linked, "docs/checklist.md": CHECKLIST},
            ),
            Path("b.json"): reviewed(
                "style",
                "2026-01-03T00:00:00+00:00",
                {"docs/conventions.md": CONVENTIONS, "docs/checklist.md": CHECKLIST},
            ),
        }
        texts = {digest(text): text.encode("utf-8") for text in (linked, CONVENTIONS, CHECKLIST)}
        guidance = rg.read_guidance(
            ["owner/repo"],
            self.records,
            {"owner/repo": self.checkout},
            rg.Reader(
                working=lambda _checkout, _path: rg.WorkingCopy(None),
                committed=lambda _checkout, _commit, _path, pinned: texts.get(pinned),
            ),
        )
        self.assertEqual(
            [
                ("security", "docs/checklist.md", 11, "docs/severity.md"),
                ("security", "docs/conventions.md", 7, "style/guide.md"),
                ("security", "docs/conventions.md", 13, "docs/glossary.md"),
                ("style", "docs/checklist.md", 11, "docs/severity.md"),
                ("style", "docs/conventions.md", 7, "style/guide.md"),
            ],
            [(item["reviewer"], item["path"], item["line"], item["reference"]) for item in guidance.unsupplied],
        )

    def test_a_report_names_an_unreadable_file_and_reads_the_rest(self) -> None:
        with unreadable("checklist.md"):
            guidance = self.read()
        self.assertEqual(
            {
                "docs/checklist.md": ("prose", "unavailable", False),
                "docs/conventions.md": ("prose", "included", True),
                "scripts/check.py": ("code", "listed", False),
            },
            self.statuses(guidance),
        )
        self.assertEqual(
            [f"GUIDANCE_UNREADABLE owner/repo docs/checklist.md fallback=none {DENIED}"],
            guidance.unreadable,
        )
        self.assertEqual([], self.read().unreadable)

    def test_the_working_copy_is_read_once_however_many_commits_and_versions_pinned_it(self) -> None:
        self.records = {
            Path("a.json"): reviewed(
                "security", "2026-01-02T00:00:00+00:00", {"docs/checklist.md": CHECKLIST}, "1" * 40
            ),
            Path("b.json"): reviewed("style", "2026-01-03T00:00:00+00:00", {"docs/checklist.md": CHECKLIST}, "2" * 40),
            Path("c.json"): reviewed("docs", "2026-01-04T00:00:00+00:00", {"docs/checklist.md": CONVENTIONS}, "3" * 40),
        }
        GitClient().output(["init", "--quiet"], directory=self.checkout)
        (self.checkout / "docs" / "checklist.md").write_text("Rewritten since.\n", encoding="utf-8")
        with mock.patch.object(rg, "_working_copy", side_effect=rg._working_copy) as read:
            guidance = self.read()
        self.assertEqual(1, read.call_count)
        self.assertEqual(["unavailable", "unavailable"], [line["status"] for line in guidance.lines])

    def test_a_file_unreadable_at_every_version_is_named_once(self) -> None:
        self.two_versions()
        with unreadable("conventions.md"):
            guidance = self.read()
        self.assertEqual(
            [f"GUIDANCE_UNREADABLE owner/repo docs/conventions.md fallback=none {DENIED}"],
            guidance.unreadable,
        )

    def test_a_file_found_at_a_commit_for_some_versions_only_says_so_once(self) -> None:
        git = GitClient()
        git.output(["init", "--quiet"], directory=self.checkout)
        git.output(["add", "."], directory=self.checkout)
        git.output(["commit", "--quiet", "-m", "Guidance"], directory=self.checkout)
        commit = git.output(["rev-parse", "HEAD"], directory=self.checkout).strip()
        self.records = {
            Path("a.json"): reviewed(
                "security", "2026-01-02T00:00:00+00:00", {"docs/conventions.md": CONVENTIONS}, commit
            ),
            Path("b.json"): reviewed(
                "style", "2026-01-03T00:00:00+00:00", {"docs/conventions.md": CONVENTIONS_LOWERED}, commit
            ),
        }
        with unreadable("conventions.md"):
            guidance = self.read()
        self.assertEqual(
            [f"GUIDANCE_UNREADABLE owner/repo docs/conventions.md fallback=partial {DENIED}"],
            guidance.unreadable,
        )
        self.assertEqual(
            {("security",): "included", ("style",): "unavailable"},
            {tuple(line["reviewers"]): line["status"] for line in guidance.lines},
        )

    def two_versions(self) -> None:
        """Two reviewers given the same checklist and different versions of the conventions."""
        self.records = {
            Path("a.json"): reviewed(
                "security",
                "2026-01-02T00:00:00+00:00",
                {"docs/conventions.md": CONVENTIONS, "docs/checklist.md": CHECKLIST},
            ),
            Path("b.json"): reviewed(
                "style",
                "2026-01-03T00:00:00+00:00",
                {"docs/conventions.md": CONVENTIONS_LOWERED, "docs/checklist.md": CHECKLIST},
            ),
        }

    def test_reviewers_given_different_versions_of_a_file_each_get_their_own(self) -> None:
        self.two_versions()
        texts = {digest(text): text.encode("utf-8") for text in (CONVENTIONS, CONVENTIONS_LOWERED, CHECKLIST)}
        guidance = rg.read_guidance(
            ["owner/repo"],
            self.records,
            {"owner/repo": self.checkout},
            rg.Reader(
                working=lambda _checkout, _path: rg.WorkingCopy(None),
                committed=lambda _checkout, _commit, _path, pinned: texts.get(pinned),
            ),
        )
        conventions = sorted(
            [
                ("docs/conventions.md", ["security"], CONVENTIONS),
                ("docs/conventions.md", ["style"], CONVENTIONS_LOWERED),
            ],
            key=lambda item: digest(item[2]),
        )
        self.assertEqual(
            [("docs/checklist.md", ["security", "style"], CHECKLIST), *conventions],
            [(line["path"], line["reviewers"], line["content"]) for line in guidance.lines],
        )
        self.assertEqual(
            [
                ("conflict", [7, 3], ["security"]),
                ("conflict", [10, 6], ["security", "style"]),
                ("duplicate", [7, 3], ["style"]),
                ("duplicate", [9, 5], ["security", "style"]),
            ],
            [(item["relation"], item["lines"], item["reviewers"]) for item in guidance.overlaps],
        )

    def test_a_version_whose_bytes_are_gone_is_unavailable_and_lends_no_reviewer_the_other(self) -> None:
        self.two_versions()
        (self.checkout / "docs" / "conventions.md").write_text(CONVENTIONS_LOWERED, encoding="utf-8", newline="\n")
        guidance = self.read()
        conventions = sorted(
            [(["security"], "unavailable", None, CONVENTIONS), (["style"], "included", CONVENTIONS_LOWERED, None)],
            key=lambda item: digest(item[3] or CONVENTIONS_LOWERED),
        )
        self.assertEqual(
            [item[:3] for item in conventions],
            [
                (line["reviewers"], line["status"], line["content"])
                for line in guidance.lines
                if line["path"] == "docs/conventions.md"
            ],
        )
        self.assertEqual(
            {("style",)}, {tuple(item["reviewers"]) for item in guidance.overlaps}, "security never read this text"
        )


def link(target: Path, at: Path) -> None:
    """A link to the folder `target` at `at`: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(at))
    else:
        at.symlink_to(target, target_is_directory=True)


@contextmanager
def unreadable(name: str) -> Iterator[None]:
    """Reading any file named `name` fails as a file locked against reading does."""
    real = Path.open

    def opened(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path.name == name:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)

    with mock.patch.object(Path, "open", opened):
        yield


@contextmanager
def failing(name: str, failures: dict[str, OSError | bool]) -> Iterator[None]:
    """Each `Path` method named in `failures`, called on a file named `name`, raises its error or returns its value."""
    with ExitStack() as stack:
        for method, outcome in failures.items():
            real = getattr(Path, method)

            def replaced(path: Path, *args: Any, _real: Any = real, _outcome: Any = outcome, **kwargs: Any) -> Any:
                if path.name != name:
                    return _real(path, *args, **kwargs)
                if isinstance(_outcome, OSError):
                    raise _outcome
                return _outcome

            stack.enter_context(mock.patch.object(Path, method, replaced))
        yield


class ReportTests(InsightFixture):
    """The report reads each repository's configured checkout and gives the synthesis its guidance."""

    @override
    def setUp(self) -> None:
        super().setUp()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.checkout = Path(temporary.name) / "checkout"
        self.files = {"docs/conventions.md": CONVENTIONS, "docs/checklist.md": CHECKLIST}
        for path, text in self.files.items():
            (self.checkout / path).parent.mkdir(parents=True, exist_ok=True)
            (self.checkout / path).write_text(text, encoding="utf-8", newline="\n")
        config = load_config(self.config_path)
        config["repositories"]["owner/repo"]["checkout_path"] = str(self.checkout)
        write_config(config, self.config_path)

    def reviewed_at(self, commit: str | None) -> None:
        """Commit a review by a repository-scoped reviewer built from the guidance files at `commit`."""
        adapter = {
            "name": "repository-reviewer",
            "scope": "repository",
            "source_commit": commit,
            "source_hashes": {path: digest(text) for path, text in self.files.items()},
        }
        self.commit("owner/repo", 7, ["Correctness"], adapter=adapter)

    def test_the_input_carries_the_text_and_the_candidates_and_the_report_prints_them(self) -> None:
        self.reviewed_at(None)
        code, out, err = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
        self.assertEqual(0, code, err)
        lines = out.splitlines()
        self.assertIn(
            "GUIDANCE_OVERLAP O1 relation=conflict similarity=1.0 repository=owner/repo docs/checklist.md:7 "
            "docs/conventions.md:3",
            lines,
        )
        self.assertIn(
            "GUIDANCE_UNSUPPLIED U1 repository=owner/repo reviewer=repository-reviewer docs/checklist.md:11 "
            "docs/severity.md",
            lines,
        )
        directory = Path(lines[0].removeprefix("REPORT ")).parent
        items = [json.loads(line) for line in (directory / rs.INPUT_NAME).read_text(encoding="utf-8").splitlines()]
        files = {item["path"]: item for item in items if item["kind"] == "guidance-file"}
        self.assertEqual(CHECKLIST, files["docs/checklist.md"]["content"])
        overlaps = [item for item in items if item["kind"] == "guidance-overlap"]
        self.assertEqual(["O1", "O2", "O3"], [item["id"] for item in overlaps])
        markdown = (directory / "insights.md").read_text(encoding="utf-8")
        self.assertIn(
            "### Guidance overlap candidates\n\n- O1 conflict (1.0) owner/repo: docs&#47;checklist&#46;md:7", markdown
        )

    def test_a_search_that_stops_at_its_budget_is_named_in_a_fact_line_and_the_input(self) -> None:
        # The skill names the line; with a budget of one visit the search stops with pairs left, and without the line
        # a report with no candidate past it would look like one whose guidance agrees.
        skill = (Path(__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")
        [named] = re.findall(r"`(GUIDANCE_SEARCH_STOPPED) <repo> pairs=<n>`", skill)
        self.reviewed_at(None)
        with mock.patch.object(rg, "CANDIDATE_BUDGET", 1):
            code, out, err = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
        self.assertEqual(0, code, err)
        lines = out.splitlines()
        self.assertEqual(f"{named} owner/repo pairs=1", lines[2])
        directory = Path(lines[0].removeprefix("REPORT ")).parent
        items = [json.loads(line) for line in (directory / rs.INPUT_NAME).read_text(encoding="utf-8").splitlines()]
        self.assertEqual(
            [{"kind": "guidance-search-stopped", "repository": "owner/repo", "pairs_compared": 1}],
            [item for item in items if item["kind"] == "guidance-search-stopped"],
        )
        code, out, err = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
        self.assertNotIn(named, out, "a search that compared every pair names none")

    def test_an_unreadable_guidance_file_is_named_and_the_report_still_written(self) -> None:
        self.reviewed_at(None)
        with unreadable("checklist.md"):
            code, out, err = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
        self.assertEqual(0, code, err)
        lines = out.splitlines()
        self.assertIn(
            f"GUIDANCE_UNREADABLE owner/repo docs/checklist.md fallback=none {DENIED}",
            lines,
        )
        directory = Path(lines[0].removeprefix("REPORT ")).parent
        items = [json.loads(line) for line in (directory / rs.INPUT_NAME).read_text(encoding="utf-8").splitlines()]
        files = {item["path"]: item for item in items if item["kind"] == "guidance-file"}
        self.assertEqual(
            [("unavailable", None), ("included", CONVENTIONS)],
            [(files[path]["status"], files[path]["content"]) for path in ("docs/checklist.md", "docs/conventions.md")],
        )

    def test_an_unreadable_file_found_at_its_commit_is_included_and_named_before_the_signals(self) -> None:
        git = GitClient()
        git.output(["init", "--quiet"], directory=self.checkout)
        git.output(["add", "."], directory=self.checkout)
        git.output(["commit", "--quiet", "-m", "Guidance"], directory=self.checkout)
        self.reviewed_at(git.output(["rev-parse", "HEAD"], directory=self.checkout).strip())
        with unreadable("checklist.md"):
            code, out, err = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
        self.assertEqual(0, code, err)
        lines = out.splitlines()
        self.assertEqual(
            [
                "MARKDOWN",
                f"GUIDANCE_UNREADABLE owner/repo docs/checklist.md fallback=commit {DENIED}",
                "GUIDANCE_OVERLAP",
            ],
            [lines[1].split()[0], lines[2], lines[3].split()[0]],
        )
        directory = Path(lines[0].removeprefix("REPORT ")).parent
        items = [json.loads(line) for line in (directory / rs.INPUT_NAME).read_text(encoding="utf-8").splitlines()]
        files = {item["path"]: item for item in items if item["kind"] == "guidance-file"}
        self.assertEqual(
            ("included", CHECKLIST), (files["docs/checklist.md"]["status"], files["docs/checklist.md"]["content"])
        )


# The characters str.splitlines breaks a line at and text_lines, as YAML 1.2 and CommonMark, does not.
TEXT_SEPARATORS = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")


class SeparatorTests(unittest.TestCase):
    def test_a_statement_runs_on_past_a_separator_commonmark_does_not_break_at(self) -> None:
        for separator in TEXT_SEPARATORS:
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                self.assertEqual(
                    [(1, f"Keep one queue.{separator}- Retry twice."), (3, "Then stop.")],
                    rg._statements(f"Keep one queue.{separator}- Retry twice.\n\nThen stop.\n"),
                )

    def test_an_unsupplied_reference_is_placed_on_the_line_commonmark_breaks(self) -> None:
        sources = {"security": rg.Source(REVIEWED, None, {"docs/a.md": "h"})}
        for separator in TEXT_SEPARATORS:
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                texts = {("docs/a.md", "h"): f"Intro{separator}See `docs/b.md`.\n"}
                self.assertEqual(
                    [
                        {
                            "repository": "r",
                            "reviewer": "security",
                            "path": "docs/a.md",
                            "line": 1,
                            "reference": "docs/b.md",
                        }
                    ],
                    rg.unsupplied("r", texts, sources),
                )


class LinkDestinationTests(unittest.TestCase):
    def test_a_link_resolves_from_the_guidance_files_folder_or_from_the_root_after_a_slash(self) -> None:
        # `_resolved` kept a root-absolute destination's `/`, so `[a](/x.md)` in `dir/g.md` was the unsupplied
        # `dir///x.md` even for a reviewer given `x.md`.
        lines = ["[a](/x.md)", "[b](/docs/y.md)", "[c](./z.md)", "[d](../w.md)", "[e](/../out.md)", "`/x.md`"]
        sources = {"security": rg.Source(REVIEWED, None, {"dir/g.md": "h", "x.md": "h"})}
        found = rg.unsupplied("r", {("dir/g.md", "h"): "\n".join(lines) + "\n"}, sources)
        self.assertEqual(
            [(2, "docs/y.md"), (3, "dir/z.md"), (4, "w.md")],
            [(item["line"], item["reference"]) for item in found],
        )

    def test_a_code_path_s_leading_dot_slash_is_the_root_and_a_link_s_text_is_not_a_code_path(self) -> None:
        # `./x.md` in code was compared as written, so it was unsupplied to a reviewer given `x.md` while `x.md` and
        # `/x.md` were not; and a path in a link's text was read again as a code path, here the unsupplied `docs/y.md`.
        lines = ["Read `./x.md`.", "[`docs/y.md`](y.md '`docs/y.md`')", "[r]: <y.md> `docs/y.md`", "`./q.md`"]
        sources = {"security": rg.Source(REVIEWED, None, {"dir/g.md": "h", "x.md": "h", "dir/y.md": "h"})}
        found = rg.unsupplied("r", {("dir/g.md", "h"): "\n".join(lines) + "\n"}, sources)
        self.assertEqual([(4, "q.md")], [(item["line"], item["reference"]) for item in found])

    def test_a_code_path_is_a_code_span_that_pairs_whole_backtick_runs(self) -> None:
        # changed: the single-backtick pattern this read before read `guide.md` from between a double run and `y`,
        # and `b.md` from inside a span written with two backticks. The last line is the stated limit: a span's
        # text is matched as written, so a padded path is no path.
        lines = [
            "See `docs/a.md`.",
            "see ``x``guide.md`y`",
            "see ``a`b.md``",
            "see ``docs/c.md`` too",
            "` d.md `",
            "See `docs/README.md`.",
        ]
        sources = {"security": rg.Source(REVIEWED, None, {"dir/g.md": "h"})}
        found = rg.unsupplied("r", {("dir/g.md", "h"): "\n".join(lines) + "\n"}, sources)
        self.assertEqual(
            [(1, "docs/a.md"), (4, "docs/c.md"), (6, "docs/README.md")],
            [(item["line"], item["reference"]) for item in found],
        )

    def test_a_code_path_holds_every_character_a_path_written_in_prose_holds(self) -> None:
        # changed: CODE_PATH took only `[A-Za-z0-9_./-]`, so a span naming `docs/c++.md` or `docs/über.md` was no path,
        # and guidance naming such a file the reviewer was not given read as fully supplied. A path is read as a link's
        # destination is: an inner `./` and a doubled `/` dropped, and a backslash a separator on Windows only, so a
        # backslash path is rooted there and one name beside the guidance file elsewhere.
        lines = [
            "Read `docs/c++.md` and `docs/über.md` and `docs/a.md`.",
            "`docs/x@y.md` `docs/PROGRA~1.md` `docs/Q&A.md` `docs/50%.md` `docs\\b.md` `\\docs\\c.md`",
            "`~/a.md` `@a.md` `+a.md` `$HOME/a.md` `cat docs/a.md` `C:/a.md` `it's.md` `a=b.md` `a,b.md` `**/*.md`",
            "`docs/./e.md`",
            "`docs//f.md`",
        ]
        backslashed = ["docs/b.md", "/docs/c.md"] if sys.platform == "win32" else ["docs\\b.md", "\\docs\\c.md"]
        sources = {"security": rg.Source(REVIEWED, None, {"dir/g.md": "h"})}
        found = rg.unsupplied("r", {("dir/g.md", "h"): "\n".join(lines) + "\n"}, sources)
        self.assertEqual(
            [
                (1, "docs/c++.md"),
                (1, "docs/über.md"),
                (1, "docs/a.md"),
                (2, "docs/x@y.md"),
                (2, "docs/PROGRA~1.md"),
                (2, "docs/Q&A.md"),
                (2, "docs/50%.md"),
                (2, backslashed[0]),
                (2, backslashed[1]),
                (4, "docs/e.md"),
                (5, "docs/f.md"),
            ],
            [(item["line"], item["reference"]) for item in found],
        )

    def test_a_code_path_holding_a_space_is_no_path(self) -> None:
        # The stated limit: a span holding a space is more often a command that names a path than a path, so it is
        # no path, as a prose path holding one is read only from after its last space.
        lines = ["`my notes.md`", "`cat docs/a.md`"]
        sources = {"security": rg.Source(REVIEWED, None, {"dir/g.md": "h"})}
        self.assertEqual([], rg.unsupplied("r", {("dir/g.md", "h"): "\n".join(lines) + "\n"}, sources))

    def test_a_code_path_a_fenced_or_indented_code_block_shows_is_not_a_reference(self) -> None:
        # changed: each line was read alone, so a backticked path inside an example, which GitHub renders as the
        # block's text, was reported as a reference the reviewer was not given.
        lines = [
            "Guidance prose.",
            "",
            "```text",
            "Run `docs/a.md` here.",
            "```",
            "~~~",
            "`docs/b.md`",
            "~~~",
            "",
            "    `docs/c.md`",
            "",
            "- Item:",
            "",
            "  ```text",
            "  `docs/d.md`",
            "  ```",
            "",
            "> ```text",
            "> `docs/f.md`",
            "> ```",
            "",
            "See `docs/e.md`.",
        ]
        sources = {"security": rg.Source(REVIEWED, None, {"dir/g.md": "h"})}
        found = rg.unsupplied("r", {("dir/g.md", "h"): "\n".join(lines) + "\n"}, sources)
        self.assertEqual([(22, "docs/e.md")], [(item["line"], item["reference"]) for item in found])

    def test_a_link_names_the_file_commonmark_reads_its_destination_as(self) -> None:
        # The pattern before link_destinations kept `%20` and a backslash escape, refused `<…>`, read no definition,
        # read a link in a code span, and took `mailto:` for a file beside the guidance.
        lines = [
            "[a](my%20rules.md)",
            "[b](<my notes.md>)",
            "[c](a\\(1\\).md)",
            "[d]: <the defs.md>",
            "[^1]: <a footnote.md>",
            "[Note]: see [e](b%2Dc.md)",
            "[x]: two.md words",
            "[f](mailto:mail.md) `[g](in-code.md)`",
            "[h](rules\\win.md#step)",
        ]
        sources = {"security": rg.Source(REVIEWED, None, {"docs/a.md": "h"})}
        found = rg.unsupplied("r", {("docs/a.md", "h"): "\n".join(lines) + "\n"}, sources)
        self.assertEqual(
            [
                (1, "docs/my rules.md"),
                (2, "docs/my notes.md"),
                (3, "docs/a(1).md"),
                (4, "docs/the defs.md"),
                (6, "docs/b-c.md"),
                # A backslash is read as the platform reads one in a path: a separator on Windows only.
                (9, "docs/" + Path("rules\\win.md").as_posix()),
            ],
            [(item["line"], item["reference"]) for item in found],
        )


# The scaling test reads the same characters as eight lines and as one line eight times as long, each line a run of
# links whose text holds a code path, and counts the steps of each reading. A reader whose steps grow with the text's
# length takes about as many either way, a ratio of 1.000 here; with link_targets' Cover.overlaps put back to a check
# of each path against every link on its line, unsupplied took 6.681 times the steps on one shape as on the other. The
# bound is the two ratios' geometric midpoint.
SCALING_LINES = 8
SCALING_LINKS = 1000
SCALING_BOUND = derived_bound(1.000, 6.681)
# A reading that masks the code spans of a line again for each link on it takes as many steps either way, since the
# masking runs in C, so the probe reads the long shape too: unsupplied read 36.0 characters for each character at HEAD,
# and 23,309 with link_targets' spans masked again for each link. The bound is about twice the first.
SCALING_READ_PER_CHARACTER = 72
# The modules whose patterns and text the probe reads a reviewer's unsupplied references through.
SCALING_PROBED = [rg, link_targets, link_destinations, markdown_sections, prose_paths, text_lines]


def _assert_scales_with_the_text(read: Callable[[str], object], unit: str) -> None:
    """Fail when `read` takes SCALING_BOUND times the steps on one shape of `unit` as on the other, or reads
    SCALING_READ_PER_CHARACTER times the characters of the long one."""
    short = "\n".join([unit * SCALING_LINKS] * SCALING_LINES) + "\n"
    long = unit * SCALING_LINKS * SCALING_LINES + "\n"
    assert_steps_alike(read, short, long, SCALING_LINKS * SCALING_LINES, SCALING_BOUND)
    assert_reads_per_character(read, long, SCALING_READ_PER_CHARACTER, SCALING_PROBED, LINE_HELPERS)


def test_unsupplied_takes_work_in_proportion_to_a_line_of_links_with_code_in_their_text() -> None:
    # Each code path was checked against every link on its line, so a line of 8000 links whose text held one took
    # about 8 times as long as eight lines of 1000.
    sources = {"security": rg.Source(REVIEWED, None, {"dir/g.md": "h"})}
    _assert_scales_with_the_text(
        lambda text: rg.unsupplied("r", {("dir/g.md", "h"): text}, sources), "[`docs/a.md`](d/b.md) "
    )
