"""Fixture tests for tests/validation/silent_reverts.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import executable_locator
import hidden_comments
import markdown_sections
import silent_reverts
import text_lines
from git_client import MISSING_GIT, GitError, GitResult
from silent_reverts import Revert, declarations, find_reverts, silent_revert_problems
from test_git_client import signed_commit
from test_steps_in_proportion import assert_steps_in_proportion, derived_bound
from test_text_reading import LINE_HELPERS, assert_reads_per_character
from validation_support import REPOSITORY_ROOT

from tests import run_validation
from tools import release_notes
from tools.release_notes import ReleaseNotesError

# The audit's case: a pull request merged, and sixteen minutes later the next one's squash put five of its files
# back as they were.
UNDONE = "3915bc7deb83c80b8f5b8dbbdf26df6b1c6d774c"
UNDOING = "f8330dc129a59fa33c78106c1755cdca31e1a946"
# The paths as those commits named them, before the hidden cores took their prefix.
UNDONE_FILES = [
    "docs/code-review-operations.md",
    "skills/code-review-core/scripts/review_github.py",
    "skills/code-review-core/scripts/test_review_core.py",
    "skills/review-document/scripts/review_document.py",
    "skills/review-document/scripts/test_review_document.py",
]


@contextlib.contextmanager
def git_not_on_path() -> Iterator[None]:
    """PATH names a folder that does not exist and no link folder is searched, so the real locator finds no git and
    the real client raises its own failure."""
    nowhere = str(Path(__file__).resolve().parent / "no git here")
    with mock.patch.dict(os.environ, {"PATH": nowhere}), mock.patch.object(executable_locator, "link_folders", list):
        yield


def timed_out(command: list[str], timeout: float) -> GitResult:
    """The real runner's failure when git does not finish within the client's time limit."""
    raise GitError(f"{' '.join(command)} did not finish within {timeout:g} seconds", kind="timeout")


class SilentRevertFixture(unittest.TestCase):
    """A throwaway repository whose main squash-merges pull requests, and a branch off it."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.root = self.home / "repository with spaces"
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *arguments: str) -> str:
        completed = subprocess.run(
            ["git", "-C", str(self.root), *arguments], check=True, capture_output=True, encoding="utf-8"
        )
        return completed.stdout.strip()

    def commit(self, message: str, files: Mapping[str, str | None]) -> str:
        """Commit files, a None deleting one, and return the commit."""
        for name, text in files.items():
            path = self.root / name
            if text is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(text.encode())
        self.git("add", "-A")
        message_file = self.home / "message.txt"
        message_file.write_bytes(message.encode())
        self.git("commit", "-q", "--allow-empty", "-F", str(message_file))
        return self.git("rev-parse", "HEAD")

    def publish(self) -> None:
        """Point origin/main at main, as a fetched clone has it."""
        self.git("update-ref", "refs/remotes/origin/main", "refs/heads/main")

    def history(self) -> str:
        """Main with a first commit and a pull request that changed a.txt; returns the pull request's commit."""
        self.commit("start (#1)", {"a.txt": "one\n", "b.txt": "bee\n"})
        merged = self.commit("feat: change a (#11)", {"a.txt": "two\n"})
        self.publish()
        self.git("checkout", "-q", "-b", "feat/branch")
        return merged

    def declaring(self, path: str, commit: str) -> str:
        return f"Closes #7\n\nWhy.\n\n## Changes\n\n- Reverts `{path}` to its state before {commit[:7]}.\n"

    def test_a_silent_revert_fails_naming_the_file_the_commit_and_its_pull_request(self) -> None:
        merged = self.history()
        self.commit("fix: unrelated, with a stale a.txt", {"a.txt": "one\n", "b.txt": "bees\n"})
        problems = silent_revert_problems(self.root, "Closes #7\n")
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith(f"a.txt: the pull request returns it to its state before {merged[:12]}"))
        self.assertIn("(pull request #11: feat: change a (#11))", problems[0])
        self.assertIn(f"`Reverts `a.txt` to its state before {merged[:12]}`", problems[0])

    def test_a_declared_revert_passes(self) -> None:
        merged = self.history()
        self.commit("revert: a", {"a.txt": "one\n"})
        self.assertEqual([], silent_revert_problems(self.root, self.declaring("a.txt", merged)))
        self.assertEqual([], silent_revert_problems(self.root, f"Reverts `a.txt` to its state before {merged.upper()}"))

    def test_a_declaration_in_a_comment_or_of_another_file_or_commit_does_not_count(self) -> None:
        merged = self.history()
        start = self.git("rev-parse", "main~1")
        self.commit("revert: a", {"a.txt": "one\n"})
        for body in (
            f"<!-- {self.declaring('a.txt', merged)} -->",
            self.declaring("b.txt", merged),
            self.declaring("a.txt", start),
            f"This reverts `a.txt` to its state before {merged[:7]}.",
        ):
            with self.subTest(body=body):
                self.assertEqual(
                    ["a.txt"], [problem.split(":", 1)[0] for problem in silent_revert_problems(self.root, body)]
                )

    def test_an_unrelated_change_a_new_file_and_a_deletion_pass(self) -> None:
        self.history()
        self.commit("feat: more", {"b.txt": "bees\n", "c.txt": "new\n"})
        self.assertEqual([], silent_revert_problems(self.root, ""))
        self.commit("chore: drop a", {"a.txt": None})
        self.assertEqual([], silent_revert_problems(self.root, ""))

    def test_a_branch_left_behind_that_merges_main_in_is_judged_by_its_content(self) -> None:
        self.commit("start (#1)", {"a.txt": "one\n", "b.txt": "bee\n"})
        self.git("checkout", "-q", "-b", "feat/branch")
        self.commit("feat: b", {"b.txt": "bees\n"})
        self.git("checkout", "-q", "main")
        self.commit("feat: change a (#11)", {"a.txt": "two\n"})
        self.publish()
        self.git("checkout", "-q", "feat/branch")
        # Behind main, the branch never touched a.txt, so its diff from the merge base leaves a.txt alone.
        self.assertEqual([], silent_revert_problems(self.root, ""))
        self.git("merge", "-q", "--no-edit", "origin/main")
        self.assertEqual([], silent_revert_problems(self.root, ""))

    def test_a_merge_whose_conflict_took_the_branchs_stale_side_fails(self) -> None:
        # Continuous integration checks out the merge of the pull request into main, so main's tip is the merge base.
        self.commit("start (#1)", {"a.txt": "one\n", "b.txt": "bee\n"})
        self.git("checkout", "-q", "-b", "feat/branch")
        self.commit("feat: a and b", {"a.txt": "one\nmore\n", "b.txt": "bees\n"})
        self.git("checkout", "-q", "main")
        merged = self.commit("feat: change a (#11)", {"a.txt": "two\n"})
        self.publish()
        self.git("checkout", "-q", "--detach", "main")
        subprocess.run(["git", "-C", str(self.root), "merge", "-q", "feat/branch"], capture_output=True, check=False)
        self.commit("Merge feat/branch into main", {"a.txt": "one\n"})
        problems = silent_revert_problems(self.root, "")
        self.assertEqual(["a.txt"], [problem.split(":", 1)[0] for problem in problems])
        self.assertIn(merged[:12], problems[0])

    def test_a_file_main_deleted_brought_back_as_it_was_is_a_revert(self) -> None:
        self.commit("start (#1)", {"a.txt": "one\n", "b.txt": "bee\n"})
        removed = self.commit("chore: drop a (#12)", {"a.txt": None})
        self.publish()
        self.git("checkout", "-q", "-b", "feat/branch")
        self.commit("feat: b, with a stale a.txt", {"a.txt": "one\n", "b.txt": "bees\n"})
        self.assertEqual([Revert("a.txt", removed, "chore: drop a (#12)")], find_reverts(self.root))

    def test_an_added_file_matching_a_version_main_changed_before_deleting_it_names_that_change(self) -> None:
        self.commit("start (#1)", {"a.txt": "one\n", "b.txt": "bee\n"})
        changed = self.commit("feat: change a (#11)", {"a.txt": "two\n"})
        self.commit("chore: drop a (#12)", {"a.txt": None})
        self.publish()
        self.git("checkout", "-q", "-b", "feat/branch")
        self.commit("feat: b, with the first a.txt", {"a.txt": "one\n", "b.txt": "bees\n"})
        self.assertEqual([Revert("a.txt", changed, "feat: change a (#11)")], find_reverts(self.root))

    def test_the_newest_state_the_file_returns_to_is_named(self) -> None:
        self.commit("start (#1)", {"a.txt": "one\n"})
        self.commit("feat: two (#2)", {"a.txt": "two\n"})
        third = self.commit("feat: three (#3)", {"a.txt": "three\n"})
        fourth = self.commit("feat: two again (#4)", {"a.txt": "two\n"})
        self.publish()
        self.git("checkout", "-q", "-b", "feat/branch")
        self.commit("feat: three", {"a.txt": "three\n"})
        self.assertEqual([Revert("a.txt", fourth, "feat: two again (#4)")], find_reverts(self.root))
        self.commit("feat: one", {"a.txt": "two\n"})
        self.assertEqual([], find_reverts(self.root))
        self.assertNotEqual(third, fourth)

    def test_a_state_older_than_the_window_is_not_named(self) -> None:
        self.commit("start (#1)", {"a.txt": "one\n"})
        self.commit("feat: two (#2)", {"a.txt": "two\n"})
        self.commit("feat: unrelated (#3)", {"b.txt": "bee\n"})
        self.publish()
        self.git("checkout", "-q", "-b", "feat/branch")
        self.commit("fix: a", {"a.txt": "one\n"})
        self.assertEqual(["a.txt"], [revert.path for revert in find_reverts(self.root)])
        with mock.patch.object(silent_reverts, "COMMITS_BEFORE_MERGE_BASE", 1):
            self.assertEqual([], find_reverts(self.root))

    def test_without_a_body_the_branchs_commit_messages_declare_and_with_one_they_do_not(self) -> None:
        merged = self.history()
        self.commit(f"revert: a\n\n{self.declaring('a.txt', merged)}", {"a.txt": "one\n"})
        self.assertEqual([], silent_revert_problems(self.root))
        self.assertEqual(["a.txt"], [problem.split(":", 1)[0] for problem in silent_revert_problems(self.root, "")])

    def test_a_subject_holding_the_old_separators_or_an_entrys_shape_names_its_commit(self) -> None:
        # The bytes an earlier reader split commits and subjects on, and a subject that reads as a --raw entry.
        for index, subject in enumerate(
            ("feat: \x01 change a (#11)", "feat: \x02 change a (#11)", ":100644 100644 a b M (#11)")
        ):
            with self.subTest(subject=repr(subject)):
                self.root = self.home / f"repository {index}"
                self.root.mkdir()
                self.git("init", "-q", "-b", "main")
                self.commit("start (#1)", {"a.txt": "one\n", "b.txt": "bee\n"})
                merged = self.commit(subject, {"a.txt": "two\n"})
                self.publish()
                self.git("checkout", "-q", "-b", "feat/branch")
                self.commit("fix: unrelated, with a stale a.txt", {"a.txt": "one\n", "b.txt": "bees\n"})
                [problem] = silent_revert_problems(self.root, "Closes #7\n")
                self.assertIn(f"before {merged[:12]} (pull request #11: {subject})", problem)

    def signed_commit(self, message: str, files: Mapping[str, str]) -> str:
        """Commit files on main as a commit object carrying an SSH signature header, which git cannot verify, so a log
        that shows signatures prints a line about it, and return the commit."""
        for name, text in files.items():
            (self.root / name).write_bytes(text.encode())
        self.git("add", "-A")
        tree = self.git("write-tree")
        parent = self.git("rev-parse", "HEAD")
        commit = signed_commit(self.root, tree, parent, message)
        self.git("update-ref", "refs/heads/main", commit)
        self.git("reset", "-q", "--hard", commit)
        return commit

    def test_a_signed_commit_is_named_by_its_own_name_where_the_log_shows_signatures(self) -> None:
        # The repository's own configuration, never the user's: log.showSignature makes git print the signature
        # check's lines before each commit of a log, and the SSH program named here does not exist, so none runs.
        self.git("config", "log.showSignature", "true")
        self.git("config", "gpg.ssh.program", str(self.home / "no program here"))
        self.commit("start (#1)", {"a.txt": "one\n", "b.txt": "bee\n"})
        merged = self.signed_commit("feat: change a (#11)", {"a.txt": "two\n"})
        self.assertIn("No signature", self.git("log", "-1", "--format=%H", merged), "the setting shows signatures")
        self.publish()
        self.git("checkout", "-q", "-b", "feat/branch")
        self.commit("fix: unrelated, with a stale a.txt", {"a.txt": "one\n", "b.txt": "bees\n"})
        problems = silent_revert_problems(self.root, "Closes #7\n")
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith(f"a.txt: the pull request returns it to its state before {merged[:12]}"))
        self.assertIn("(pull request #11: feat: change a (#11))", problems[0])

    def test_a_listing_cut_short_is_refused_never_read_as_fewer_entries(self) -> None:
        entry = ":100644 100644 " + "1" * 40 + " " + "2" * 40 + " M\0"
        for listing in (entry, entry + "a.txt", f"{entry}a.txt\0{entry}"):
            with (
                self.subTest(listing=listing),
                mock.patch.object(silent_reverts, "_git", return_value=listing),
                self.assertRaises(GitError) as raised,
            ):
                silent_reverts.changed_blobs(self.root, "base", "head")
            self.assertTrue(str(raised.exception).startswith("git diff printed a listing this cannot read: "))

    def test_a_log_listing_cut_short_is_refused_never_read_as_fewer_states(self) -> None:
        commit = "1" * 40
        entry = ":100644 100644 " + "2" * 40 + " " + "3" * 40 + " M\0"
        for listing in (f"{commit}\0subject\0\n{entry}", f"{commit}\0subject\0\n{entry}a.txt", f"{commit}\0subject"):
            with (
                self.subTest(listing=listing),
                mock.patch.object(silent_reverts, "_git", return_value=listing),
                self.assertRaises(GitError) as raised,
            ):
                silent_reverts.earlier_states(self.root, "main", None, ["a.txt"])
            self.assertTrue(str(raised.exception).startswith("git log printed a listing this cannot read: "))

    def test_a_git_that_cannot_run_or_finish_is_a_problem_line(self) -> None:
        # The real helper's git missing, or out of time: before and after the check finds origin/main.
        self.history()
        self.commit("fix: unrelated, with a stale a.txt", {"a.txt": "one\n"})
        for failing, reason in (
            (git_not_on_path(), MISSING_GIT),
            (mock.patch.object(release_notes.CLIENT, "runner", timed_out), "did not finish within "),
            (
                mock.patch.object(silent_reverts, "find_reverts", side_effect=ReleaseNotesError("no history")),
                "no history",
            ),
        ):
            with self.subTest(reason=reason), failing:
                [problem] = silent_revert_problems(self.root, "")
                self.assertTrue(problem.startswith("the silent-revert check cannot read the history: "), problem)
                self.assertIn(reason, problem)

    def test_a_shallow_probe_git_cannot_answer_is_a_problem_line_never_a_full_clone(self) -> None:
        # git failing the probe prints nothing, which read as an answer would take the clone for a full one.
        self.history()
        self.commit("fix: unrelated, with a stale a.txt", {"a.txt": "one\n"})
        real = release_notes.git

        def failing_probe(root: Path, *arguments: str) -> GitResult:
            if "--is-shallow-repository" in arguments:
                return GitResult(128, "", "fatal: cannot probe\n")
            return real(root, *arguments)

        with mock.patch.object(release_notes, "git", failing_probe):
            [problem] = silent_revert_problems(self.root, "")
        self.assertTrue(problem.startswith("the silent-revert check cannot read the history: "), problem)
        self.assertIn("fatal: cannot probe", problem)

    def test_without_origin_main_the_check_says_how_to_fetch_it(self) -> None:
        self.commit("start (#1)", {"a.txt": "one\n"})
        problems = silent_revert_problems(self.root, "")
        self.assertEqual(1, len(problems))
        self.assertIn("`git fetch origin refs/heads/main:refs/remotes/origin/main`", problems[0])

    def test_the_fetch_it_prints_brings_back_origin_main_in_a_clone_of_one_other_branch(self) -> None:
        self.commit("start (#1)", {"a.txt": "one\n"})
        self.git("branch", "feature")
        # git looks a short source name up among origin's tags before its branches.
        self.git("tag", "main")
        self.commit("next (#2)", {"a.txt": "two\n"})
        clone = self.home / "one branch"
        self.git("clone", "-q", "--single-branch", "--branch", "feature", self.root.as_uri(), str(clone))
        [problem] = silent_revert_problems(clone, "")
        [command] = re.findall(r"`git ([^`]+)`", problem)
        self.git("-C", str(clone), *command.split())
        self.assertEqual(
            self.git("rev-parse", "refs/heads/main"),
            self.git("-C", str(clone), "rev-parse", "refs/remotes/origin/main"),
        )
        self.assertEqual([], silent_revert_problems(clone, ""))

    def run_with_body(self, body: str | None) -> tuple[int, str]:
        body_file = self.home / "pull request body.md"
        if body is not None:
            body_file.write_text(body, encoding="utf-8")
        output = io.StringIO()
        with (
            mock.patch.object(silent_reverts, "REPOSITORY_ROOT", self.root),
            mock.patch.object(run_validation, "tool_versions", return_value={}),
            mock.patch.object(run_validation, "report_prerequisite_problems", return_value=[]),
            mock.patch.object(run_validation, "all_jobs", return_value=[]),
            mock.patch.object(run_validation, "append_step_summary"),
            contextlib.redirect_stdout(output),
        ):
            arguments = ["-k", "*SilentRevertPolicies.*"]
            if body is not None:
                arguments += ["--pr-body", str(body_file)]
            status = run_validation.main(arguments)
        return status, output.getvalue()

    def test_the_runner_reads_the_declaration_from_the_body_file(self) -> None:
        merged = self.history()
        self.commit("revert: a", {"a.txt": "one\n"})
        status, output = self.run_with_body("Closes #7\n")
        self.assertEqual(1, status, output)
        self.assertIn(f"a.txt: the pull request returns it to its state before {merged[:12]}", output)
        status, output = self.run_with_body(self.declaring("a.txt", merged))
        self.assertEqual(0, status, output)
        self.assertIn("1 policy checks and 0 suite jobs", output)


class SilentRevertDeclarations(unittest.TestCase):
    def test_a_declaration_is_a_line_of_its_own_or_a_list_item_outside_comments(self) -> None:
        body = (
            "Reverts `a b.txt` to its state before ABCDEF1.\r\n"
            "* Reverts `c.txt` to its state before 1234567890\n"
            "<!-- Reverts `d.txt` to its state before 1234567 -->\n"
            "It reverts `e.txt` to its state before 1234567.\n"
            "Reverts `f.txt` to its state before 123456.\n"
        )
        self.assertEqual({("a b.txt", "abcdef1"), ("c.txt", "1234567890")}, declarations(body))

    def test_a_declared_path_is_the_code_span_after_reverts_read_by_whole_backtick_runs(self) -> None:
        # changed: a single-backtick reading missed a path a double-backtick span holds.
        body = "Reverts ``a`b.txt`` to its state before 1234567\nReverts `c.txt`x to its state before 1234567\n"
        self.assertEqual({("a`b.txt", "1234567")}, declarations(body))

    def test_a_declaration_a_comment_holds_across_lines_is_not_read(self) -> None:
        body = (
            "Text.\n"
            "<!--\n"
            "Reverts `a.txt` to its state before 1234567\n"
            "-->\n"
            "Reverts `b.txt` to its state before 7654321\n"
        )
        self.assertEqual({("b.txt", "7654321")}, declarations(body))

    def test_a_declaration_between_code_that_shows_comment_markers_is_read(self) -> None:
        # GitHub (`gh api markdown`) renders each `<!--` and `-->` here inside a fence or an indented code block, as
        # text, and the declaration between them as a paragraph.
        declared = "Reverts `a.txt` to its state before 1234567\n"
        self.assertEqual({("a.txt", "1234567")}, declarations(f"```text\n<!--\n```\n{declared}```text\n-->\n```\n"))
        self.assertEqual({("a.txt", "1234567")}, declarations(f"    <!-- indented\n{declared}    -->\n"))

    def test_a_declaration_after_an_unclosed_opener_in_its_paragraph_is_read(self) -> None:
        # GitHub (`gh api markdown`) shows a `<!--` no `-->` follows inside a paragraph as text, at the body's end too.
        self.assertEqual(
            {("a.txt", "1234567")}, declarations("Text <!-- x\nReverts `a.txt` to its state before 1234567")
        )

    def test_a_body_eight_times_as_long_is_read_in_about_eight_times_the_time(self) -> None:
        # Finding each comment's line by a walk of the line starts from the first is quadratic: its steps grew 32.3
        # times for eight times the body, against 8.0 for this reading, which reads about 60 characters for each of
        # the body's.
        unit = "Reverts `a.txt` to its state before 1234567 `<!--`\n<!-- c -->\n"
        assert_steps_in_proportion(declarations, unit * 100, unit * 800, 8, derived_bound(7.965, 32.259))
        probed = [silent_reverts, hidden_comments, markdown_sections, text_lines]
        assert_reads_per_character(declarations, unit * 800, 120, probed, LINE_HELPERS)

    def test_a_declaration_after_a_lone_cr_is_a_line_of_its_own(self) -> None:
        # Markdown ends a line at a lone CR, so the declaration starts a line.
        body = "Summary.\rReverts `a/b.py` to its state before abcdef1\r* Reverts `c.py` to its state before 1234567\r"
        self.assertEqual({("a/b.py", "abcdef1"), ("c.py", "1234567")}, declarations(body))

    def test_a_declaration_a_fenced_or_indented_code_block_shows_is_not_read(self) -> None:
        # changed: each line was read alone, so a declaration shown as an example in a code block, which GitHub
        # renders as the block's text, silenced the guard for the file it named.
        declared = "Reverts `a.txt` to its state before 1234567\n"
        for body in (
            f"```text\n{declared}```\n",
            f"~~~\n{declared}~~~\n",
            f"Example:\n\n    {declared}",
            f"- Example:\n\n  ```text\n  {declared}  ```\n",
            f"> ```\n> {declared}> ```\n",
        ):
            with self.subTest(body=body):
                self.assertEqual(set(), declarations(body))
                self.assertEqual({("a.txt", "1234567")}, declarations(body + "\n" + declared))


class AuditReplay(unittest.TestCase):
    def test_the_pull_request_that_undid_the_one_before_it_is_named_when_replayed(self) -> None:
        # Replayed in this repository's own history: the squash's tree against main as it stood before it merged.
        reverts = find_reverts(REPOSITORY_ROOT, UNDOING, f"{UNDOING}^")
        self.assertEqual(UNDONE_FILES, [revert.path for revert in reverts])
        self.assertEqual({(UNDONE, "#1220")}, {(revert.commit, revert.pull_request) for revert in reverts})
