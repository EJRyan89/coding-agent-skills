"""Fixture tests for tests/validation/markdown_links.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import markdown_links
from markdown_links import (
    SECURITY_DOC,
    THREAT_MODEL_DOC,
    THREAT_MODEL_SUITES,
    TRUST_MODEL_DOC,
    cited_test_problems,
    heading_slugs,
    lessons_ledger_problems,
    markdown_link_problems,
    moved_file_problems,
    moved_path_problems,
    threat_model_test_problems,
    trust_model_area_problems,
)
from test_permission_denial import can_deny_access
from validation_support import write_fixture_tree

# Leaves out a test whose permission refuses root nothing on Linux and macOS, where no mode stops root.
DENIABLE = unittest.skipUnless(can_deny_access(), "a mode refuses root nothing on Linux and macOS")

SKIP_ALLOWED = {
    "<module>": "DENIABLE leaves out, for root on Linux and macOS, a test whose permission refuses root nothing "
    "there, so that its outcome never depends on who runs it, as test_permission_denial.can_deny_access reads the "
    "user",
}


class MarkdownLinkPolicy(unittest.TestCase):
    TARGET = (
        "# Guide\n\n## The `run_validation` step_two\n\n## Notes: (draft) & more!\n\n## Notes: (draft) & more!\n\n"
        "```markdown\n## Not a heading\n```\n"
    )

    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(root, files)
            return markdown_link_problems(root)

    def test_a_root_absolute_destination_is_read_from_the_repository_root_as_github_reads_it(self) -> None:
        files = {
            "docs/guide.md": (
                "See [it](/docs/target.md#target), [gone](/docs/gone.md), and [no heading](/docs/target.md#gone).\n"
            ),
            "docs/target.md": "# Target\n",
        }
        self.assertEqual(
            [
                "docs/guide.md:1 links to /docs/gone.md, which does not exist",
                "docs/guide.md:1 links to /docs/target.md#gone, which has no heading with that slug",
            ],
            self.problems(files),
        )

    def test_a_destination_that_climbs_past_the_repository_root_leads_nowhere_however_the_disk_holds_it(self) -> None:
        # GitHub links to nothing outside the repository, so a file beside the checkout is no target.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "checkout"
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(root, {"index.md": "See [it](../beside.md).\n"})
            (Path(temporary) / "beside.md").write_text("# Beside\n", encoding="utf-8")
            self.assertEqual(
                ["index.md:1 links to ../beside.md, which leads out of the repository or to its root"],
                markdown_link_problems(root),
            )

    def test_a_link_to_the_repository_root_itself_is_reported_with_one_that_climbs_out_as_the_policy_states(
        self,
    ) -> None:
        # The policy's stated limit: link_target leaves the root itself unresolved, so a link to it is refused, never
        # read as the root folder GitHub shows.
        self.assertEqual(
            [
                "docs/guide.md:1 links to /, which leads out of the repository or to its root",
                "docs/guide.md:2 links to .., which leads out of the repository or to its root",
            ],
            self.problems({"docs/guide.md": "See [the top](/).\nSee [up](..).\n"}),
        )

    def test_fragments_follow_githubs_heading_slugs(self) -> None:
        # Backticks and punctuation go, underscores and hyphens stay, and a repeated heading is numbered.
        index = (
            "# Index\n\n## Local heading\n\n"
            "See [the step](docs/target.md#the-run_validation-step_two), [notes](docs/target.md#notes-draft--more)"
            " and [again](<docs/target.md#notes-draft--more-1>).\n"
            "Also [here](#local-heading), [the folder](docs/), ![a picture](docs/target.md 'title'),"
            " [away](https://example.com/missing.md#nowhere) and [mail](mailto:someone@example.com).\n"
            "Code is not a link: `[x](missing.md)`.\n\n"
            "```text\n[x](missing.md)\n```\n\n"
            "[reference]: docs/target.md#guide\n"
        )
        self.assertEqual([], self.problems({"index.md": index, "docs/target.md": self.TARGET}))

    def test_a_destination_is_read_as_commonmark_reads_it(self) -> None:
        # The policy's own pattern ended a bare destination at its first parenthesis and kept a backslash escape, so it
        # reported these existing files missing, and it read a link in an indented code block, which is code.
        index = (
            "# Index\n\n"
            "See [a](docs/a(1).md), [b](docs/b\\_2.md), [c](docs/my%20c.md), and [d](<docs/my d.md>).\n\n"
            "    [code](missing.md)\n"
        )
        files = {"index.md": index, "docs/a(1).md": "", "docs/b_2.md": "", "docs/my c.md": "", "docs/my d.md": ""}
        self.assertEqual([], self.problems(files))

    def test_a_link_to_a_missing_file_fails(self) -> None:
        self.assertEqual(
            ["docs/guide.md:3 links to ../missing.md, which does not exist"],
            self.problems({"docs/guide.md": "# Guide\n\nSee [gone](../missing.md).\n"}),
        )

    def test_a_link_to_something_neither_a_file_nor_a_folder_is_named_so_never_as_missing(self) -> None:
        # A pipe, as the stat of pipe.md answers it, is there but is neither a file nor a folder.
        real_stat = Path.stat
        pipe = os.stat_result((0o010644, 0, 0, 1, 0, 0, 0, 0, 0, 0))

        def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            return pipe if path.name == "pipe.md" else real_stat(path, follow_symlinks=follow_symlinks)

        with mock.patch.object(Path, "stat", stat):
            found = self.problems({"docs/guide.md": "# Guide\n\nSee [odd](pipe.md).\n", "docs/pipe.md": ""})
        self.assertEqual(["docs/guide.md:3 links to pipe.md, which is neither a file nor a folder"], found)

    def test_a_link_to_a_link_to_nothing_does_not_exist_never_as_neither_a_file_nor_a_folder(self) -> None:
        # The stat a link to nothing gives on every platform: its target is missing, the link itself is there.
        real_stat = Path.stat
        link = os.stat_result((0o120777, 0, 0, 1, 0, 0, 0, 0, 0, 0))

        def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path.name != "gone.md":
                return real_stat(path, follow_symlinks=follow_symlinks)
            if follow_symlinks:
                raise FileNotFoundError(2, "No such file or directory", str(path))
            return link

        with mock.patch.object(Path, "stat", stat):
            found = self.problems({"docs/guide.md": "# Guide\n\nSee [gone](gone.md).\n"})
        self.assertEqual(["docs/guide.md:3 links to gone.md, which does not exist"], found)

    def test_a_fragment_that_names_no_heading_fails(self) -> None:
        self.assertEqual(
            [
                "index.md:1 links to docs/target.md#the-run-validation-step-two, which has no heading with that slug",
                "index.md:2 links to docs/target.md#not-a-heading, which has no heading with that slug",
                "index.md:3 links to #missing, which has no heading with that slug",
            ],
            self.problems(
                {
                    "index.md": "[a](docs/target.md#the-run-validation-step-two)\n"
                    "[b](docs/target.md#not-a-heading)\n"
                    "[c](#missing)\n",
                    "docs/target.md": self.TARGET,
                }
            ),
        )

    def test_ignored_and_worktree_markdown_is_not_read(self) -> None:
        broken = "[gone](missing.md)\n"
        self.assertEqual(
            [],
            self.problems(
                {
                    ".gitignore": "ignored.md\n",
                    "README.md": "No link.\n",
                    "ignored.md": broken,
                    ".claude/worktrees/feat-x/README.md": broken,
                }
            ),
        )


class CitedTestPolicy(unittest.TestCase):
    # A helper beside the tests, a class defined under an `if`, as a platform's tests are, and a class whose tests are
    # its base's.
    SUITE = (
        "import unittest\n\n\ndef helper() -> None:\n    pass\n\n\ndef test_alone() -> None:\n    pass\n\n\n"
        "class Base(unittest.TestCase):\n    def test_inherited(self) -> None:\n        pass\n\n\n"
        "class Derived(Base):\n    pass\n\n\n"
        "if True:\n\n    class GuardTests(unittest.TestCase):\n        def test_held(self) -> None:\n"
        "            pass\n\n        def check(self) -> None:\n            pass\n\n\n"
        "if False:\n    pass\nelse:\n\n    class OtherwiseTests(unittest.TestCase):\n"
        "        def test_otherwise(self) -> None:\n            pass\n"
    )

    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(root, {"tests/test_a.py": self.SUITE, **files})
            return cited_test_problems(root)

    def test_cited_tests_and_test_classes_that_exist_pass(self) -> None:
        guide = (
            "# Guide\n\n"
            "Held by `tests/test_a.py::test_alone`, `tests/test_a.py::GuardTests::test_held`, and "
            "`tests/test_a.py::Derived::test_inherited`, and `tests/test_a.py::OtherwiseTests::test_otherwise`, "
            "defined under an `else`.\n"
            "The `GuardTests` cases and `test_held` in `tests/test_a.py`, and `test_alone` in `test_a.py`.\n"
            "| `GuardTests` | `test_a.py::Derived` |\n"
            "The policy `test_policy` in `tests/policy.py`, with its fixtures in `tests/test_a.py`.\n"
            "Named alone, `Derived` and `test_inherited` are defined somewhere; `subTest` is no citation.\n\n"
            "```text\n`tests/test_a.py::test_gone`\n```\n"
        )
        policy = (
            "import unittest\n\n\nclass Policies(unittest.TestCase):\n    def test_policy(self) -> None:\n"
            "        pass\n"
        )
        self.assertEqual(
            [],
            self.problems(
                {
                    "docs/guide.md": guide,
                    "tests/policy.py": policy,
                    "tests/fixtures/x/README.md": "`tests/test_a.py::test_gone`\n",
                    "docs/upgrade-notes.md": "`tests/test_a.py::test_gone`\n",
                }
            ),
        )

    def test_a_test_of_a_class_pytest_never_collects_is_no_test(self) -> None:
        # pytest collects a class only as catalogue_tests reads it: a TestCase, whatever its constructor, or a class
        # whose name starts with `Test` and whose lineage defines no __init__ or __new__.
        suite = (
            "import unittest\n\n\nclass Helper:\n    def test_guard(self) -> None:\n        pass\n\n\n"
            "class Built(unittest.TestCase):\n    def __init__(self) -> None:\n        pass\n\n"
            "    def test_built(self) -> None:\n        pass\n\n\nclass TestBuilt:\n    def __init__(self) -> None:\n"
            "        pass\n\n    def test_constructed(self) -> None:\n        pass\n"
        )
        guide = (
            "`tests/test_b.py::Helper::test_guard`, `tests/test_b.py::Helper`, `tests/test_b.py::test_guard`, "
            "`tests/test_b.py::TestBuilt::test_constructed`, and `tests/test_b.py::Built::test_built`.\n"
        )
        self.assertEqual(
            [
                "docs/guide.md:1 cites tests/test_b.py::Helper::test_guard, which tests/test_b.py does not define as a "
                "test of its class Helper",
                "docs/guide.md:1 cites tests/test_b.py::Helper, which tests/test_b.py does not define as a test or a "
                "test class",
                "docs/guide.md:1 cites tests/test_b.py::test_guard, which tests/test_b.py does not define as a test or "
                "a test class",
                "docs/guide.md:1 cites tests/test_b.py::TestBuilt::test_constructed, which tests/test_b.py does not "
                "define as a test of its class TestBuilt",
            ],
            self.problems({"tests/test_b.py": suite, "docs/guide.md": guide}),
        )

    def test_a_diamond_of_test_classes_is_read_once_per_class(self) -> None:
        # Each level is two classes over the class before, joined again by the next. A walk that kept a set of the
        # classes on each path read a class once for every path to it, two to the power of the levels; one set for
        # each question reads each class once, so each class's question reads at most every class.
        levels = 16
        suite = "import unittest\n\n\nclass C0(unittest.TestCase):\n    def test_first(self) -> None:\n        pass\n"
        for level in range(1, levels + 1):
            suite += (
                f"\n\nclass L{level}(C{level - 1}):\n    pass\n\n\nclass R{level}(C{level - 1}):\n    pass\n\n\n"
                f"class C{level}(L{level}, R{level}):\n    pass\n"
            )
        classes = 3 * levels + 1 + 4
        limit = classes * (classes + 1)
        names = markdown_links._test_names
        reads = 0

        def counted(body: list[ast.stmt]) -> set[str]:
            nonlocal reads
            reads += 1
            if reads > limit:
                raise AssertionError(f"the citation policy read a class more than {limit} times")
            return names(body)

        guide = f"`tests/test_diamond.py::C{levels}::test_first` and `tests/test_diamond.py::C{levels}::test_gone`.\n"
        with mock.patch.object(markdown_links, "_test_names", counted):
            found = self.problems({"docs/guide.md": guide, "tests/test_diamond.py": suite})
        self.assertEqual(1, len(found), found)
        self.assertIn(f"C{levels}::test_gone", found[0])

    def test_a_name_is_looked_for_only_in_the_files_its_own_sentence_names(self) -> None:
        # The second sentence's file defines the name, but the first sentence, which cites it, names only another.
        guide = "The `test_alone` test is in `tests/policy.py`. See `tests/test_a.py`.\n"
        policy = "def test_policy() -> None:\n    pass\n"
        self.assertEqual(
            ["guide.md:1 cites test_alone in tests/policy.py, where no test or test class has that name"],
            self.problems({"guide.md": guide, "tests/policy.py": policy}),
        )
        passing = "The `test_policy` check is in `tests/policy.py`. The `test_alone` test is in `tests/test_a.py`.\n"
        self.assertEqual([], self.problems({"guide.md": passing, "tests/policy.py": policy}))

    def test_a_missing_test_or_test_class_fails(self) -> None:
        guide = (
            "`tests/test_a.py::test_gone` and `tests/test_a.py::GoneTests`.\n"
            "`tests/test_a.py::GuardTests::test_gone` and `tests/test_a.py::Derived::test_held`.\n"
            "The `GoneTests` cases in `tests/test_a.py`.\n"
            "`test_gone` alone.\n"
        )
        self.assertEqual(
            [
                "guide.md:1 cites tests/test_a.py::test_gone, which tests/test_a.py does not define as a test or a "
                "test class",
                "guide.md:1 cites tests/test_a.py::GoneTests, which tests/test_a.py does not define as a test or a "
                "test class",
                "guide.md:2 cites tests/test_a.py::GuardTests::test_gone, which tests/test_a.py does not define as a "
                "test of its class GuardTests",
                "guide.md:2 cites tests/test_a.py::Derived::test_held, which tests/test_a.py does not define as a "
                "test of its class Derived",
                "guide.md:3 cites GoneTests in tests/test_a.py, where no test or test class has that name",
                "guide.md:4 cites test_gone, which no Python file defines as a test or a test class",
            ],
            self.problems({"guide.md": guide}),
        )

    def test_a_cited_helper_is_not_a_test(self) -> None:
        guide = (
            "`tests/test_a.py::helper`, `tests/test_a.py::GuardTests::check`, and `tests/test_a.py::Base::helper`.\n"
        )
        self.assertEqual(
            [
                "guide.md:1 cites tests/test_a.py::helper, which tests/test_a.py does not define as a test or a test "
                "class",
                "guide.md:1 cites tests/test_a.py::GuardTests::check, which tests/test_a.py does not define as a test "
                "of its class GuardTests",
                "guide.md:1 cites tests/test_a.py::Base::helper, which tests/test_a.py does not define as a test of "
                "its class Base",
            ],
            self.problems({"guide.md": guide}),
        )

    def test_a_missing_suite_fails_whether_named_with_its_path_or_alone(self) -> None:
        guide = (
            "`tests/test_gone.py::test_alone`, and the `GuardTests` cases in `tests/test_gone.py`.\n"
            "`test_gone.py::test_alone`.\n"
        )
        self.assertEqual(
            [
                "guide.md:1 cites tests/test_gone.py::test_alone, but tests/test_gone.py does not exist",
                "guide.md:1 cites GuardTests in tests/test_gone.py, which does not exist",
                "guide.md:2 cites test_gone.py::test_alone, but any file named test_gone.py does not exist",
            ],
            self.problems({"guide.md": guide}),
        )

    def test_a_folder_in_a_cited_suite_s_place_is_no_file_never_a_missing_suite(self) -> None:
        guide = "`tests/test_dir.py::test_alone`, and the `GuardTests` cases in `tests/test_dir.py`.\n"
        self.assertEqual(
            [
                "guide.md:1 cites tests/test_dir.py::test_alone, but tests/test_dir.py is not a file",
                "guide.md:1 cites GuardTests in tests/test_dir.py, which is not a file",
            ],
            self.problems({"guide.md": guide, "tests/test_dir.py/inner.py": ""}),
        )

    def test_the_threat_model_names_its_suites_under_the_code_review_scripts(self) -> None:
        # The contract's suites named alone are under THREAT_MODEL_SUITES, so tests/test_a.py does not hold its
        # citation.
        contract = "`test_a.py::test_alone` and `test_b.py::test_alone`.\n"
        self.assertEqual(
            [f"{THREAT_MODEL_DOC}:1 cites test_a.py::test_alone, but {THREAT_MODEL_SUITES}/test_a.py does not exist"],
            self.problems({THREAT_MODEL_DOC: contract, f"{THREAT_MODEL_SUITES}/test_b.py": self.SUITE}),
        )


class LessonsLedgerPolicy(unittest.TestCase):
    SUITE = (
        "import unittest\n\nLIMIT = 10\nLIMIT_NOTE: str = 'ten'\n\n\ndef helper() -> None:\n    def inner() -> None:\n"
        "        pass\n\n\nclass GuardTests(unittest.TestCase):\n    WAIT = 1.0\n\n"
        "    def test_held(self) -> None:\n        pass\n"
    )
    SKILL = "---\nname: a\n---\n\n# A\n\n## 3. Bug class\n\nSearch.\n"
    ENTRY = "- **Rule:** One sentence.\n- **Why:** A line.\n- **Search for:** `int(` on a `.group(`.\n"
    NOT_A_GUARD = (
        "which is not a test ID, a skill's step, a workflow, or an evaluation scenario by its path from the repository "
        "root"
    )
    # The results table of docs/skill-evaluations.md, as the evaluation runner writes it: one skill's row whose
    # model ran, with a scenario it records as not run, and one whose model did not, whose By scenario holds a reason
    # that opens with that scenario's name.
    EVALUATIONS = (
        "# Skill evaluations\n\n<!-- skill-evals:begin -->\n"
        "| Skill | Model | Model ID | Reviewer effort | Route pins | Passed | Runs | By scenario | Session model "
        "| Claude Code | Date |\n| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
        "| a | haiku | id | none | none | 9/9 | 1 | by-name 2/2, description 7/7, unrecorded not run | id | 1.0.0 "
        "| 2026-01-01 |\n"
        "| a | sonnet | not run | none | none | 0/1 | 1 | unrecorded 1/1 was refused | unknown | 1.0.0 | 2026-01-01 |\n"
        "<!-- skill-evals:end -->\n"
    )

    def problems(self, ledger: str | None, files: Mapping[str, str] | None = None) -> list[str]:
        tree = {
            "tests/test_a.py": self.SUITE,
            "skills/ejryan89-skill-core/scripts/core_a.py": self.SUITE,
            "skills/ejryan89-skill-core/scripts/broken.py": "def broken(:\n",
            "package/__init__.py": "LIMIT = 1\n",
            ".claude/skills/a/scripts/core_b.py": "LIMIT = 1\n",
            "skills/x/scripts/twin.py": "LIMIT = 1\n",
            "skills/y/scripts/twin.py": "LIMIT = 1\n",
            ".claude/skills/a/SKILL.md": self.SKILL,
            ".github/workflows/watch.yml": "on: workflow_dispatch\n",
            "docs/skill-evaluations.md": self.EVALUATIONS,
            "tests/fixtures/skill-evals/a/description/scenario.json": "{}\n",
            "tests/fixtures/skill-evals/a/unrecorded/scenario.json": "{}\n",
            "tests/fixtures/skill-evals/a/by/scenario.json": "{}\n",
            **(files or {}),
        }
        if ledger is not None:
            tree["docs/lessons.md"] = ledger
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(root, tree)
            return lessons_ledger_problems(root)

    def test_a_catalogue_that_cannot_be_read_or_holds_no_pattern_is_named_so(self) -> None:
        self.assertEqual(["docs/lessons.md does not exist"], self.problems(None))
        self.assertEqual(["docs/lessons.md has no '## Patterns' section"], self.problems("# Lessons\n"))
        self.assertEqual(
            ["docs/lessons.md has no pattern under '## Patterns'"], self.problems("## Patterns\n\nNone yet.\n")
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "docs" / "lessons.md").mkdir(parents=True)
            self.assertEqual(["docs/lessons.md is not a file"], lessons_ledger_problems(root))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "docs").mkdir()
            (root / "docs" / "lessons.md").write_bytes(b"## Patterns\n\xff\n")
            self.assertEqual(
                [
                    "docs/lessons.md cannot be read: 'utf-8' codec can't decode byte 0xff in position 12: "
                    "invalid start byte"
                ],
                lessons_ledger_problems(root),
            )

    def test_patterns_whose_use_or_guard_resolves_or_that_give_a_reason_pass(self) -> None:
        ledger = (
            "# Lessons\n\nPreamble with `tests/test_a.py::helper`, which no pattern cites.\n\n## Patterns\n\n"
            f"### Every guard resolves\n\n{self.ENTRY}"
            "- **Guard:** `tests/test_a.py::GuardTests::test_held`, `tests/test_a.py::GuardTests`,"
            " `tests/test_a.py::test_held`, `.claude/skills/a/SKILL.md#3-bug-class`,\n"
            "  and `.github/workflows/watch.yml`.\n"
            "- **Examples:** #12, and no number at all.\n\n"
            f"### Every mechanism resolves\n\n{self.ENTRY}"
            "- **Use:** `tests.test_a:helper`, `tests.test_a:LIMIT`, `core_a:LIMIT_NOTE`, `core_a:GuardTests`,\n"
            "  `core_a:GuardTests.WAIT`, `tests.test_a:GuardTests.test_held`, `core_b:LIMIT`, and `package:LIMIT`.\n"
            "- **Guard:** `.github/workflows/watch.yml`.\n\n"
            f"### A mechanism no check can hold\n\n{self.ENTRY}- **Use:** `core_a:helper`.\n"
            "- **No guard:** A reader cannot tell it from the code.\n\n"
            f"### No check can tell\n\n{self.ENTRY}- **No guard:** The mechanism is in #12.\n\n"
            "```markdown\n### A fenced heading is no pattern\n```\n"
        )
        self.assertEqual([], self.problems(ledger))

    def test_a_pattern_with_neither_a_guard_nor_a_reason_fails(self) -> None:
        ledger = (
            f"# Lessons\n\n## Patterns\n\n### Nothing holds it\n\n{self.ENTRY}\n"
            f"### An empty reason\n\n{self.ENTRY}- **No guard:**\n\n"
            f"### No reference\n\n{self.ENTRY}- **Guard:** the review\n- **Use:** the helper\n\n"
            f"### Both\n\n{self.ENTRY}- **Guard:** `.github/workflows/watch.yml`\n- **No guard:** None is possible.\n\n"
            f"### A mechanism alone\n\n{self.ENTRY}- **Use:** `core_a:helper`.\n"
        )
        self.assertEqual(
            [
                "docs/lessons.md:5 the pattern 'Nothing holds it' names neither a Guard nor, under No guard, the "
                "reason no guard is possible",
                "docs/lessons.md:11 the pattern 'An empty reason' names neither a Guard nor, under No guard, the "
                "reason no guard is possible",
                "docs/lessons.md:23 the pattern 'No reference' names no guard in a code span",
                "docs/lessons.md:24 the pattern 'No reference' names no mechanism in a code span",
                "docs/lessons.md:26 the pattern 'Both' names both a guard and the reason no guard is possible",
                "docs/lessons.md:34 the pattern 'A mechanism alone' names neither a Guard nor, under No guard, the "
                "reason no guard is possible",
            ],
            self.problems(ledger),
        )

    def test_a_guard_naming_a_skill_file_of_the_wrong_kind_is_named_so_never_as_missing(self) -> None:
        ledger = f"# Lessons\n\n## Patterns\n\n### Folder\n\n{self.ENTRY}- **Guard:** `.claude/skills/b/SKILL.md#a`\n"
        self.assertEqual(
            [
                "docs/lessons.md:10 the pattern 'Folder' cites .claude/skills/b/SKILL.md#a, but "
                ".claude/skills/b/SKILL.md is not a file"
            ],
            self.problems(ledger, {".claude/skills/b/SKILL.md/inner.md": ""}),
        )
        workflow = f"# Lessons\n\n## Patterns\n\n### Folder\n\n{self.ENTRY}- **Guard:** `.github/workflows/ci.yml`\n"
        self.assertEqual(
            [
                "docs/lessons.md:10 the pattern 'Folder' cites .github/workflows/ci.yml, but "
                ".github/workflows/ci.yml is not a file"
            ],
            self.problems(workflow, {".github/workflows/ci.yml/inner.yml": ""}),
        )

    def test_a_guard_that_does_not_resolve_fails(self) -> None:
        ledger = (
            f"# Lessons\n\n## Patterns\n\n### Gone\n\n{self.ENTRY}- **Guard:**"
            " `tests/test_a.py::test_gone`, `tests/test_a.py::helper`, `tests/test_gone.py::test_held`,"
            " `test_a.py::test_held`, `.claude/skills/a/SKILL.md#4-gone`, `.claude/skills/b/SKILL.md#a`,"
            " `docs/guide.md#a`, `.github/workflows/gone.yml`, and `GuardTests`,\n"
            "  and on its continuation line `tests/test_a.py::GoneTests`.\n"
            "- **Rule:** Not a guard: `tests/test_a.py::GoneTests`.\n"
        )
        prefix = "docs/lessons.md:10 the pattern 'Gone'"
        self.assertEqual(
            [
                "docs/lessons.md:12 the pattern 'Gone' names the field 'Rule' more than once",
                f"{prefix} cites tests/test_a.py::test_gone, which tests/test_a.py does not define as a test or a "
                "test class",
                f"{prefix} cites tests/test_a.py::helper, which tests/test_a.py does not define as a test or a test "
                "class",
                f"{prefix} cites tests/test_gone.py::test_held, but tests/test_gone.py does not exist",
                f"{prefix} names test_a.py::test_held, {self.NOT_A_GUARD}",
                f"{prefix} cites .claude/skills/a/SKILL.md#4-gone, which names no heading of .claude/skills/a/SKILL.md",
                f"{prefix} cites .claude/skills/b/SKILL.md#a, but .claude/skills/b/SKILL.md does not exist",
                f"{prefix} names docs/guide.md#a, {self.NOT_A_GUARD}",
                f"{prefix} cites .github/workflows/gone.yml, but .github/workflows/gone.yml does not exist",
                f"{prefix} names GuardTests, {self.NOT_A_GUARD}",
                "docs/lessons.md:11 the pattern 'Gone' cites tests/test_a.py::GoneTests, which tests/test_a.py does "
                "not define as a test or a test class",
            ],
            self.problems(ledger, {"docs/guide.md": "# A\n"}),
        )

    def test_a_folder_named_like_a_mechanism_s_module_is_no_candidate_never_a_refusal_or_an_ambiguity(self) -> None:
        # core_a.py is a folder at the repository root, so the module resolves to the skill's file alone.
        ledger = (
            f"# Lessons\n\n## Patterns\n\n### A folder beside\n\n{self.ENTRY}- **Use:** `core_a:LIMIT`.\n"
            "- **No guard:** A reader cannot tell it from the code.\n"
        )
        self.assertEqual([], self.problems(ledger, {"core_a.py/notes.txt": ""}))

    def test_a_mechanism_that_does_not_resolve_fails(self) -> None:
        ledger = (
            f"# Lessons\n\n## Patterns\n\n### Gone\n\n{self.ENTRY}- **Use:**"
            " `tests.test_a:gone`, `core_a:inner`, `core_a:GuardTests.gone`, `core_a:helper.inner`, `tests.gone:x`,"
            " `test_a:helper`, `twin:LIMIT`,\n"
            "  `broken:broken`, `tests/test_a.py::helper`, `core_a:GuardTests.WAIT.real`, `core_a`, and `helper`.\n"
            "- **No guard:** A reader cannot tell it from the code.\n"
        )
        prefix = "docs/lessons.md:10 the pattern 'Gone'"
        scripts = "skills/ejryan89-skill-core/scripts"
        form = "which is not a module and a name, <module>:<name> or <module>:<class>.<name>"
        problems = self.problems(ledger)
        unreadable = f"docs/lessons.md:11 the pattern 'Gone' uses broken:broken, but {scripts}/broken.py does not parse"
        # The parser's own words after the prefix differ between Python releases.
        self.assertTrue(problems[7].startswith(unreadable), problems[7])
        self.assertEqual(
            [
                f"{prefix} uses tests.test_a:gone, which tests/test_a.py does not define at module level",
                f"{prefix} uses core_a:inner, which {scripts}/core_a.py does not define at module level",
                f"{prefix} uses core_a:GuardTests.gone, which the class GuardTests of {scripts}/core_a.py does not "
                "define",
                f"{prefix} uses core_a:helper.inner, but helper in {scripts}/core_a.py is not a class",
                f"{prefix} uses tests.gone:x, but no module tests.gone is importable from the repository root or a "
                "skill's scripts",
                f"{prefix} uses test_a:helper, but no module test_a is importable from the repository root or a "
                "skill's scripts",
                f"{prefix} uses twin:LIMIT, but the module twin is ambiguous: skills/x/scripts/twin.py or "
                "skills/y/scripts/twin.py",
                problems[7],
                f"docs/lessons.md:11 the pattern 'Gone' names tests/test_a.py::helper, {form}",
                f"docs/lessons.md:11 the pattern 'Gone' names core_a:GuardTests.WAIT.real, {form}",
                f"docs/lessons.md:11 the pattern 'Gone' names core_a, {form}",
                f"docs/lessons.md:11 the pattern 'Gone' names helper, {form}",
            ],
            problems,
        )

    def test_a_pattern_without_its_rule_its_why_or_a_search_fails(self) -> None:
        guard = "- **Guard:** `.github/workflows/watch.yml`\n"
        ledger = (
            f"# Lessons\n\n## Patterns\n\n### Unsearched\n\n- **Rule:** One.\n- **Why:** A line.\n{guard}\n"
            f"### Searched in prose\n\n- **Rule:** One.\n- **Why:** A line.\n- **Search for:** the same call.\n"
            f"{guard}\n### Bare\n\n- **Search for:** `int(`\n{guard}\n"
            f"### Empty fields\n\n- **Rule:**\n- **Why:**\n- **Search for:** `int(`\n{guard}"
        )
        self.assertEqual(
            [
                "docs/lessons.md:5 the pattern 'Unsearched' names no form a violation takes under Search for, each "
                "in a code span",
                "docs/lessons.md:11 the pattern 'Searched in prose' names no form a violation takes under Search "
                "for, each in a code span",
                "docs/lessons.md:18 the pattern 'Bare' states no Rule",
                "docs/lessons.md:18 the pattern 'Bare' states no Why",
                "docs/lessons.md:23 the pattern 'Empty fields' states no Rule",
                "docs/lessons.md:23 the pattern 'Empty fields' states no Why",
            ],
            self.problems(ledger),
        )

    def test_a_field_the_catalogue_does_not_define_fails(self) -> None:
        ledger = (
            f"# Lessons\n\n## Patterns\n\n### Counted\n\n{self.ENTRY}- **Found in:** #12, #13\n"
            "- **Guard:** `.github/workflows/watch.yml`\n- **Lesson:** Text.\n"
        )
        self.assertEqual(
            [
                "docs/lessons.md:10 the pattern 'Counted' names the field 'Found in', which a pattern does not have",
                "docs/lessons.md:12 the pattern 'Counted' names the field 'Lesson', which a pattern does not have",
            ],
            self.problems(ledger),
        )

    def test_prompt_patterns_whose_prompt_and_guard_resolve_pass(self) -> None:
        # A prompt is a file, or a heading of a Markdown one, and a guard may be an evaluation scenario a row records.
        ledger = (
            f"# Lessons\n\n## Patterns\n\n### Coded\n\n{self.ENTRY}- **No guard:** A reader cannot tell.\n\n"
            f"## Prompt patterns\n\n### Asked\n\n{self.ENTRY}"
            "- **Prompt:** `.claude/skills/a/SKILL.md#3-bug-class`, `.github/workflows/watch.yml`, and\n"
            "  `.claude/skills/a/SKILL.md`.\n"
            "- **Guard:** `tests/fixtures/skill-evals/a/description`, `tests/fixtures/skill-evals/a/by-name`,\n"
            "  `tests/test_a.py::GuardTests`.\n"
            "- **Caught by:** CI.\n- **Examples:** #12\n\n"
            f"### Unguarded\n\n{self.ENTRY}- **Prompt:** `.claude/skills/a/SKILL.md`\n"
            "- **No guard:** A brief lives outside the repository.\n"
        )
        self.assertEqual([], self.problems(ledger, {"tests/fixtures/skill-evals/a/by-name/scenario.json": "{}\n"}))

    def test_a_prompt_field_outside_prompt_patterns_or_a_prompt_pattern_without_one_fails(self) -> None:
        guard = "- **No guard:** A reader cannot tell.\n"
        ledger = (
            f"# Lessons\n\n## Patterns\n\n### Coded\n\n{self.ENTRY}- **Prompt:** `.claude/skills/a/SKILL.md`\n"
            f"- **Caught by:** CI.\n{guard}\n## Prompt patterns\n\n### Unplaced\n\n{self.ENTRY}{guard}\n"
            f"### Empty\n\n{self.ENTRY}- **Prompt:**\n{guard}\n"
            f"### In prose\n\n{self.ENTRY}- **Prompt:** the brief\n{guard}\n"
            f"### Coloured\n\n{self.ENTRY}- **Prompt:** `.claude/skills/a/SKILL.md`\n- **Colour:** red\n{guard}"
        )
        self.assertEqual(
            [
                "docs/lessons.md:10 the pattern 'Coded' names the field 'Prompt', which only a pattern under "
                "'## Prompt patterns' has",
                "docs/lessons.md:11 the pattern 'Coded' names the field 'Caught by', which only a pattern under "
                "'## Prompt patterns' has",
                "docs/lessons.md:16 the pattern 'Unplaced' states no Prompt",
                "docs/lessons.md:23 the pattern 'Empty' states no Prompt",
                "docs/lessons.md:36 the pattern 'In prose' names no prompt in a code span",
                "docs/lessons.md:45 the pattern 'Coloured' names the field 'Colour', which a pattern does not have",
            ],
            self.problems(ledger),
        )

    def test_a_prompt_that_does_not_resolve_fails(self) -> None:
        ledger = (
            f"# Lessons\n\n## Patterns\n\n### Coded\n\n{self.ENTRY}- **No guard:** A reader cannot tell.\n\n"
            f"## Prompt patterns\n\n### Gone\n\n{self.ENTRY}- **Prompt:** `.claude/skills/a/SKILL.md#4-gone`,"
            " `.claude/skills/b/SKILL.md`, `tests/test_a.py#a`, `../outside.md`, `/root.md`, `a b.md`, and\n"
            "  `.claude/skills/c/SKILL.md`.\n- **No guard:** A reader cannot tell.\n"
        )
        prefix = "docs/lessons.md:19 the pattern 'Gone'"
        form = "which is not a file by its path from the repository root, with a heading's fragment"
        self.assertEqual(
            [
                f"{prefix} names the prompt .claude/skills/a/SKILL.md#4-gone, which names no heading of "
                ".claude/skills/a/SKILL.md",
                f"{prefix} names the prompt .claude/skills/b/SKILL.md, but .claude/skills/b/SKILL.md does not exist",
                f"{prefix} names the prompt tests/test_a.py#a, but tests/test_a.py is not Markdown, whose headings a "
                "fragment names",
                f"{prefix} names ../outside.md, {form}",
                f"{prefix} names /root.md, {form}",
                f"{prefix} names a b.md, {form}",
                "docs/lessons.md:20 the pattern 'Gone' names the prompt .claude/skills/c/SKILL.md, but "
                ".claude/skills/c/SKILL.md is not a file",
            ],
            self.problems(ledger, {".claude/skills/c/SKILL.md/inner.md": ""}),
        )

    def test_an_evaluation_scenario_that_is_missing_or_unrecorded_fails(self) -> None:
        ledger = (
            f"# Lessons\n\n## Patterns\n\n### Scenarios\n\n{self.ENTRY}- **Guard:**"
            " `tests/fixtures/skill-evals/a/gone`, `tests/fixtures/skill-evals/b/description`,\n"
            "  `tests/fixtures/skill-evals/a/unrecorded`, `tests/fixtures/skill-evals/a/by`, and\n"
            "  `tests/fixtures/skill-evals/a/file`.\n"
        )
        prefix = "the pattern 'Scenarios' cites tests/fixtures/skill-evals"
        self.assertEqual(
            [
                f"docs/lessons.md:10 {prefix}/a/gone, but tests/fixtures/skill-evals/a/gone does not exist",
                f"docs/lessons.md:10 {prefix}/b/description, but tests/fixtures/skill-evals/b/description does not "
                "exist",
                f"docs/lessons.md:11 {prefix}/a/unrecorded, which no row of docs/skill-evaluations.md records as run "
                "for a",
                f"docs/lessons.md:11 {prefix}/a/by, which no row of docs/skill-evaluations.md records as run for a",
                f"docs/lessons.md:12 {prefix}/a/file, but tests/fixtures/skill-evals/a/file is not a folder",
            ],
            self.problems(ledger, {"tests/fixtures/skill-evals/a/file": "{}\n"}),
        )
        unread = (
            f"# Lessons\n\n## Patterns\n\n### Scenarios\n\n{self.ENTRY}"
            "- **Guard:** `tests/fixtures/skill-evals/a/description`\n"
        )
        self.assertEqual(
            [
                f"docs/lessons.md:10 {prefix}/a/description, but docs/skill-evaluations.md cannot be read: the "
                "results file needs one <!-- skill-evals:begin --> line and one <!-- skill-evals:end --> line"
            ],
            self.problems(unread, {"docs/skill-evaluations.md": "# Skill evaluations\n"}),
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(
                root, {"docs/lessons.md": unread, "tests/fixtures/skill-evals/a/description/scenario.json": "{}\n"}
            )
            self.assertEqual(
                [
                    f"docs/lessons.md:10 {prefix}/a/description, but docs/skill-evaluations.md, which records each "
                    "scenario's runs, does not exist"
                ],
                lessons_ledger_problems(root),
            )
            (root / "docs" / "skill-evaluations.md").mkdir()
            self.assertEqual(
                [
                    f"docs/lessons.md:10 {prefix}/a/description, but docs/skill-evaluations.md, which records each "
                    "scenario's runs, is not a file"
                ],
                lessons_ledger_problems(root),
            )

    @DENIABLE
    @unittest.skipIf(sys.platform == "win32", "Windows reads a file whatever its POSIX mode bits say")
    def test_a_results_file_that_cannot_be_read_is_named_with_the_reason(self) -> None:
        ledger = (
            f"# Lessons\n\n## Patterns\n\n### Scenarios\n\n{self.ENTRY}"
            "- **Guard:** `tests/fixtures/skill-evals/a/description`\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(
                root,
                {
                    "docs/lessons.md": ledger,
                    "docs/skill-evaluations.md": self.EVALUATIONS,
                    "tests/fixtures/skill-evals/a/description/scenario.json": "{}\n",
                },
            )
            results = root / "docs" / "skill-evaluations.md"
            results.chmod(0)
            try:
                problems = lessons_ledger_problems(root)
            finally:
                results.chmod(0o644)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(
            problems[0].startswith(
                "docs/lessons.md:10 the pattern 'Scenarios' cites tests/fixtures/skill-evals/a/description, but "
                "docs/skill-evaluations.md cannot be read: [Errno 13]"
            ),
            problems,
        )

    PROMPTED = (
        "# Lessons\n\n## Patterns\n\n### Coded\n\n- **Rule:** One sentence.\n- **Why:** A line.\n"
        "- **Search for:** `int(`\n- **No guard:** A reader cannot tell.\n\n## Prompt patterns\n\n### Asked\n\n"
        "- **Rule:** One sentence.\n- **Why:** A line.\n- **Search for:** `int(`\n"
        "- **Prompt:** `docs/guide.md#a`\n- **No guard:** A reader cannot tell.\n"
    )

    def test_a_prompt_that_is_not_utf8_is_named_with_the_reason(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(root, {"docs/lessons.md": self.PROMPTED})
            (root / "docs" / "guide.md").write_bytes(b"# A\n\xff\n")
            problems = lessons_ledger_problems(root)
        self.assertEqual(
            [
                "docs/lessons.md:19 the pattern 'Asked' names the prompt docs/guide.md#a, but docs/guide.md cannot be "
                "read: 'utf-8' codec can't decode byte 0xff in position 4: invalid start byte"
            ],
            problems,
        )

    @DENIABLE
    @unittest.skipIf(sys.platform == "win32", "Windows reads a file whatever its POSIX mode bits say")
    def test_a_prompt_that_cannot_be_read_is_named_with_the_reason(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(root, {"docs/lessons.md": self.PROMPTED, "docs/guide.md": "# A\n"})
            guide = root / "docs" / "guide.md"
            guide.chmod(0)
            try:
                problems = lessons_ledger_problems(root)
            finally:
                guide.chmod(0o644)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(
            problems[0].startswith(
                "docs/lessons.md:19 the pattern 'Asked' names the prompt docs/guide.md#a, but docs/guide.md cannot be "
                "read: [Errno 13]"
            ),
            problems,
        )

    def test_a_missing_catalogue_section_or_an_empty_one_fails(self) -> None:
        self.assertEqual(["docs/lessons.md does not exist"], self.problems(None))
        # A folder in the catalogue's place is named so, never as a catalogue that does not exist.
        self.assertEqual(["docs/lessons.md is not a file"], self.problems(None, {"docs/lessons.md/inner.md": ""}))
        self.assertEqual(["docs/lessons.md has no '## Patterns' section"], self.problems("# Lessons\n\nProse.\n"))
        self.assertEqual(
            ["docs/lessons.md has no pattern under '## Patterns'"],
            self.problems("# Lessons\n\n## Patterns\n\nProse.\n\n## After\n\n### Not a pattern\n"),
        )


class ThreatModelPolicy(unittest.TestCase):
    TABLE = (
        "# Contract\n\n## Threat model\n\n"
        "| The author controls | The suite guarantees | Held by |\n| --- | --- | --- |\n"
        "| Diff text | Data only. | `test_adversarial_inputs.py::test_held`, `test_a.py::test_in_a_class` |\n"
        "| Paths | Excluded. | `test_a.py::test_held`, the `Tests` cases in `test_adversarial_inputs.py` |\n"
        "| Links | Excluded. | the snapshot tests |\n"
        "| Blobs | Exact bytes. | `test_adversarial_inputs.py::Tests::test_in_a_class` |\n\n"
        "## Formats\n\n| `not_cited.py::test_x` |\n"
    )

    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, files)
            return threat_model_test_problems(root)

    def test_a_row_that_names_no_adversarial_test_by_its_id_fails(self) -> None:
        self.assertEqual(
            [
                f"{THREAT_MODEL_DOC}: the threat-model row 'Paths' names no test in test_adversarial_inputs.py",
                f"{THREAT_MODEL_DOC}: the threat-model row 'Links' names no test in test_adversarial_inputs.py",
            ],
            self.problems({THREAT_MODEL_DOC: self.TABLE}),
        )

    def test_rows_that_each_name_an_adversarial_test_pass(self) -> None:
        table = (
            "# Contract\n\n## Threat model\n\n"
            "| The author controls | The suite guarantees | Held by |\n| --- | --- | --- |\n"
            "| Diff text | Data only. | `test_adversarial_inputs.py::test_held`, `test_a.py::test_in_a_class` |\n"
            "| Blobs | Exact bytes. | `test_a.py::test_held`, `test_adversarial_inputs.py::Tests::test_in_a_class` |\n"
        )
        self.assertEqual([], self.problems({THREAT_MODEL_DOC: table}))

    def test_a_citation_whose_closing_backtick_is_part_of_a_longer_run_names_no_test(self) -> None:
        # CommonMark reads a span only between whole runs of one length, so neither run here opens one, and the row
        # cites nothing in code. The old reader closed the span on the double run's first backtick.
        table = (
            "# Contract\n\n## Threat model\n\n"
            "| The author controls | The suite guarantees | Held by |\n| --- | --- | --- |\n"
            "| Runs | Text. | `test_adversarial_inputs.py::test_held`` |\n"
        )
        self.assertEqual(
            [f"{THREAT_MODEL_DOC}: the threat-model row 'Runs' names no test in test_adversarial_inputs.py"],
            self.problems({THREAT_MODEL_DOC: table}),
        )

    def test_a_contract_without_the_table_fails(self) -> None:
        self.assertEqual(
            [f"{THREAT_MODEL_DOC} has no table under '## Threat model'"],
            self.problems({THREAT_MODEL_DOC: "# Contract\n\n## Formats\n"}),
        )


class TrustModelAreaPolicy(unittest.TestCase):
    DESIGN = (
        "# Design\n\n## Trust model\n\n"
        "| Boundary | What it holds | Why | Where |\n| --- | --- | --- | --- |\n"
        "| The deployer | Writes skills. | Runtimes load them. | Recovery. |\n"
        "| A grant | Restricts nothing. | Approval only. | Granting tools. |\n\n"
        "## Invariants\n\n| Not a boundary | x | y | z |\n"
    )

    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, files)
            return trust_model_area_problems(root)

    def security(self, *items: str) -> str:
        listed = "".join(f"{item}\n" for item in items)
        return f"# Security policy\n\n## Security-sensitive areas\n\n{listed}\n## Other\n\n- **Not a boundary**: x.\n"

    def test_every_boundary_with_an_area_and_unnamed_items_pass(self) -> None:
        security = self.security(
            "- **The deployer**: writes outside a root.", "- **A grant**: too broad.", "- secrets."
        )
        self.assertEqual([], self.problems({TRUST_MODEL_DOC: self.DESIGN, SECURITY_DOC: security}))

    def test_a_boundary_with_no_area_and_an_area_with_no_boundary_fail(self) -> None:
        security = self.security("- **The deployer**: writes outside a root.", "- **A grants**: too broad.")
        self.assertEqual(
            [
                f"{SECURITY_DOC}: no security-sensitive area names the trust-model boundary 'A grant' of "
                f"{TRUST_MODEL_DOC}",
                f"{SECURITY_DOC}: the security-sensitive area 'A grants' names no trust-model boundary of "
                f"{TRUST_MODEL_DOC}",
            ],
            self.problems({TRUST_MODEL_DOC: self.DESIGN, SECURITY_DOC: security}),
        )

    def test_a_design_without_the_table_or_a_policy_without_the_section_fails(self) -> None:
        self.assertEqual(
            [f"{TRUST_MODEL_DOC} has no table under '## Trust model'"],
            self.problems({TRUST_MODEL_DOC: "# Design\n\n## Trust model\n\nProse.\n", SECURITY_DOC: "# S\n"}),
        )
        self.assertEqual(
            [f"{SECURITY_DOC} has no '## Security-sensitive areas' section"],
            self.problems({TRUST_MODEL_DOC: self.DESIGN, SECURITY_DOC: "# Security policy\n"}),
        )


class MovedPathPolicy(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(root, files)
            return moved_path_problems(root)

    def test_each_moved_file_named_by_its_new_path_passes(self) -> None:
        files = {
            "README.md": "See [Contributing](.github/CONTRIBUTING.md) and `.github/SECURITY.md`.\n",
            "docs/guide.md": "Read [Disclosure](../.github/SECURITY.md#disclosure); "
            "`requirements/requirements-dev.in`.\n",
            ".github/workflows/validate.yml": "run: python -m pip install -r requirements/requirements-mutation.txt\n",
            ".github/CONTRIBUTING.md": "Follow the [code of conduct](CODE_OF_CONDUCT.md).\n",
        }
        self.assertEqual([], self.problems(files))

    def test_a_root_path_in_a_document_or_a_github_file_fails(self) -> None:
        files = {
            "README.md": "As `CONTRIBUTING.md` says, and [SECURITY.md](.github/SECURITY.md).\n",
            "docs/guide.md": "Climb to ../CODE_OF_CONDUCT.md for it.\n",
            ".github/workflows/validate.yml": "run: python -m pip install -r requirements-dev.txt\n",
            ".claude/skills/demo/SKILL.md": "Pinned in 'requirements-mutation.in'.\n",
            # A link in a file that is not Markdown is no destination markdown_link_problems reads, so its path is
            # read here as any other.
            ".github/ISSUE_TEMPLATE/config.yml": "about: See [policy](<SECURITY.md>).\n",
        }
        self.assertEqual(
            [
                ".claude/skills/demo/SKILL.md:1 names requirements-mutation.in, which moved to "
                "requirements/requirements-mutation.in",
                ".github/ISSUE_TEMPLATE/config.yml:1 names SECURITY.md, which moved to .github/SECURITY.md",
                ".github/workflows/validate.yml:1 names requirements-dev.txt, which moved to "
                "requirements/requirements-dev.txt",
                "README.md:1 names CONTRIBUTING.md, which moved to .github/CONTRIBUTING.md",
                "README.md:1 names SECURITY.md, which moved to .github/SECURITY.md",
                "docs/guide.md:1 names ../CODE_OF_CONDUCT.md, which moved to .github/CODE_OF_CONDUCT.md",
            ],
            self.problems(files),
        )

    def test_what_the_policy_leaves_to_others_or_does_not_read_passes(self) -> None:
        files = {
            # A link's destination, in every form CommonMark reads one, is markdown_link_problems', which reports the
            # old path missing.
            "docs/guide.md": (
                "See [the guide](../CONTRIBUTING.md), [policy](<../SECURITY.md>), and "
                "[conduct]( ../CODE_OF_CONDUCT.md).\n\n[policy]: ../SECURITY.md\n"
            ),
            # A compile runs in the pins' folder, as each lock's header records it.
            "docs/dependency-updates.md": "python -m piptools compile --generate-hashes requirements-dev.in\n",
            # Release notes keep a release's paths; a shipped skill or agent names the examined repository's files.
            "docs/upgrade-notes.md": "Install with `-r requirements-dev.txt`.\n",
            "skills/demo/SKILL.md": "Read the repository's CONTRIBUTING.md.\n",
            "agents/helper.md": "Read the repository's SECURITY.md.\n",
            "tests/fixtures/demo/README.md": "See CONTRIBUTING.md.\n",
            # Another file of a moved name, or a longer name, is not the moved file.
            "docs/other.md": "Neither `docs/SECURITY.md` nor `requirements-dev.txt.bak` nor `OLD_SECURITY.md`.\n",
            # Only Markdown and the files under .github/ are documents.
            "tools/demo.py": "# Reads SECURITY.md.\n",
            # The stated limits: a root path written with ./, and a URL to the repository's file, are not read.
            "docs/limits.md": (
                "See ./SECURITY.md and https://github.com/owner/repo/blob/main/SECURITY.md or "
                "[the policy](https://github.com/owner/repo/blob/main/SECURITY.md).\n"
            ),
        }
        self.assertEqual([], self.problems(files))

    def test_a_tree_with_no_document_is_refused_and_the_files_beside_one_are_not_read(self) -> None:
        # The files the policy does not read name every moved file from the root, so alone they leave it nothing to
        # judge, and beside a document that names none they are not reported.
        unread = {"tools/demo.py": "".join(f"# {moved}\n" for moved in markdown_links.MOVED_OFF_ROOT)}
        unread["requirements/requirements-mutation.in"] = "-r requirements-dev.in\n"
        self.assertEqual(
            ["no document this policy reads was read, so the moved path policy could not judge anything"],
            self.problems(unread),
        )
        self.assertEqual([], self.problems({**unread, "README.md": "Nothing moved.\n"}))
        for moved, folder in markdown_links.MOVED_OFF_ROOT.items():
            with self.subTest(moved=moved):
                self.assertEqual(
                    [f"README.md:1 names {moved}, which moved to {folder}/{moved}"],
                    self.problems({**unread, "README.md": f"See {moved}.\n"}),
                )


class MovedFilePolicy(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, files)
            return moved_file_problems(root)

    def tree(self) -> dict[str, str]:
        return {f"{folder}/{moved}": "x\n" for moved, folder in markdown_links.MOVED_OFF_ROOT.items()}

    def test_each_moved_file_in_its_folder_passes(self) -> None:
        self.assertEqual([], self.problems(self.tree()))

    def test_a_moved_file_missing_from_its_folder_or_back_at_the_root_fails(self) -> None:
        files = self.tree()
        del files[".github/SECURITY.md"]
        # A folder in a moved file's place is named as what it is, never as missing.
        del files[".github/CONTRIBUTING.md"]
        files[".github/CONTRIBUTING.md/notes.md"] = "x\n"
        files["requirements-dev.txt"] = "x\n"
        self.assertEqual(
            [
                ".github/CONTRIBUTING.md is not a file, though MOVED_OFF_ROOT names it",
                ".github/SECURITY.md is missing, though MOVED_OFF_ROOT names it",
                "requirements-dev.txt is at the repository root, though MOVED_OFF_ROOT moved it to requirements/",
            ],
            self.problems(files),
        )


class LinkDestinationStatTests(unittest.TestCase):
    def test_a_link_destination_whose_stat_fails_is_refused_never_reported_missing(self) -> None:
        import contextlib
        from unittest import mock

        import markdown_links

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "a.md").write_text("[b](b.md#heading)\n", encoding="utf-8")
            (root / "b.md").write_text("# Heading\n", encoding="utf-8")
            target = root / "b.md"
            real_stat, real_exists, real_is_file = Path.stat, Path.exists, Path.is_file

            def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
                if path == target:
                    raise PermissionError(13, "Access is denied", str(path))
                return real_stat(path, follow_symlinks=follow_symlinks)

            def exists(path: Path, *rest: object, **options: object) -> bool:
                return False if path == target else real_exists(path)

            def is_file(path: Path, *rest: object, **options: object) -> bool:
                return False if path == target else real_is_file(path)

            with contextlib.ExitStack() as stack:
                stack.enter_context(
                    mock.patch.object(markdown_links, "repository_files", return_value=[root / "a.md", target])
                )
                for name, replacement in (("stat", stat), ("exists", exists), ("is_file", is_file)):
                    stack.enter_context(mock.patch.object(Path, name, replacement))
                with self.assertRaises(PermissionError) as raised:
                    markdown_links.markdown_link_problems(root)
            self.assertEqual(str(target), raised.exception.filename)


# The characters str.splitlines breaks a line at and text_lines, as YAML 1.2 and CommonMark, does not.
TEXT_SEPARATORS = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")


class SeparatorTests(unittest.TestCase):
    def test_a_heading_starts_only_a_line_commonmark_breaks(self) -> None:
        for separator in TEXT_SEPARATORS:
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                self.assertEqual({"title-other"}, heading_slugs(f"# Title{separator}# Other\n"))
