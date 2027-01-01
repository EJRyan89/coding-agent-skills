"""Regression tests for the one reading of a repository's worktrees and of what each checkout has changed."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import override

sys.path.insert(0, str(Path(__file__).resolve().parent))

from git_client import GitClient, GitError, GitResult
from git_worktrees import (
    NO_OPTIONAL_LOCKS,
    Change,
    Distance,
    Worktree,
    changed_paths,
    changes,
    distance,
    list_worktrees,
    untracked_files,
)


def answering(output: str, returncode: int = 0, stderr: str = "") -> tuple[GitClient, list[list[str]]]:
    """A client whose runner records each command and answers every one with output."""
    calls: list[list[str]] = []

    def run(command: Sequence[str], timeout: float) -> GitResult:
        calls.append(list(command))
        return GitResult(returncode, output, stderr)

    return GitClient(run), calls


# The AppleDouble header and the first bytes after it, as macOS writes a sidecar on a FAT or exFAT volume, written out
# so the reading is held to the bytes macOS writes, not to the constant it uses.
SIDECAR_BYTES = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"


class RepositoryTestCase(unittest.TestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="git worktrees "))).resolve()
        self.repository = self.root / "a repository"
        self.git(self.root, "init", "-q", "-b", "main", str(self.repository))
        (self.repository / "README.md").write_text("readme\n", encoding="utf-8")
        self.git(self.repository, "add", "README.md")
        self.git(self.repository, "commit", "-q", "-m", "first")

    def git(self, directory: Path, *arguments: str) -> str:
        return subprocess.run(
            ["git", "-C", str(directory), *arguments], capture_output=True, text=True, encoding="utf-8", check=True
        ).stdout.strip()


class DistanceTests(unittest.TestCase):
    """A count is given only where git holds the history it counts."""

    def distance(self, counts: str, shallow: str) -> tuple[Distance, list[str]]:
        """The distance where git answers these, and the commands asked."""
        asked: list[str] = []

        def run(command: Sequence[str], timeout: float) -> GitResult:
            asked.append(command[3])
            return GitResult(0, counts if command[3] == "rev-list" else shallow, "")

        return distance(GitClient(run), "/hub", "a", "b"), asked

    def test_a_whole_history_gives_both_counts(self) -> None:
        self.assertEqual((Distance(3, 2), ["rev-list", "rev-parse"]), self.distance("3\t2\n", "false\n"))

    def test_two_commits_that_are_one_need_no_history(self) -> None:
        self.assertEqual((Distance(0, 0), ["rev-list"]), self.distance("0\t0\n", "true\n"))

    def test_a_shallow_clone_keeps_a_zero_and_no_other_count(self) -> None:
        for counts, expected in {
            "0\t5\n": Distance(0, None),
            "5\t0\n": Distance(None, 0),
            "1\t1\n": Distance(None, None),
        }.items():
            with self.subTest(counts=counts):
                self.assertEqual(expected, self.distance(counts, "true\n")[0])

    def test_an_answer_git_does_not_give_raises(self) -> None:
        for counts, shallow in (("x\n", "false\n"), ("1\t\n", "false\n"), ("1\t2\n", "--is-shallow-repository\n")):
            with self.subTest(counts=counts, shallow=shallow), self.assertRaises(GitError):
                self.distance(counts, shallow)


class WorktreeListingTests(RepositoryTestCase):
    def test_each_worktree_is_read_with_its_branch_or_detached_head_and_the_main_one_first(self) -> None:
        head = self.git(self.repository, "rev-parse", "HEAD")
        on_branch, detached = self.root / "on a branch", self.root / "detached"
        self.git(self.repository, "worktree", "add", "-q", "-b", "feat/demo", str(on_branch))
        self.git(self.repository, "worktree", "add", "-q", "--detach", str(detached))
        main, *linked = list_worktrees(GitClient(), on_branch)
        self.assertTrue(Path(main.path).samefile(self.repository), main)
        self.assertEqual((head, "main", True), (main.head, main.branch, main.main))
        # Git lists linked worktrees in the order the filesystem gives their records.
        read = {(tree.head, tree.branch, tree.main) for tree in linked if Path(tree.path).samefile(on_branch)}
        read |= {(tree.head, tree.branch, tree.main) for tree in linked if Path(tree.path).samefile(detached)}
        self.assertEqual({(head, "feat/demo", False), (head, None, False)}, read)
        self.assertEqual(2, len(linked))

    def test_a_path_that_holds_a_line_break_is_read_whole(self) -> None:
        # Windows refuses such a name, so git's own listing of one stands in.
        client, calls = answering(
            "worktree /hub\0HEAD 1111\0branch refs/heads/main\0\0"
            "worktree /hub/.claude/worktrees/feat-a\nb\0HEAD 2222\0detached\0\0"
            "worktree /hub/locked\0HEAD 3333\0branch refs/heads/fix/x\0locked held\nhere\0\0"
            "worktree /hub/gone\0HEAD 4444\0detached\0prunable gitdir file points to non-existent location\0\0"
        )
        self.assertEqual(
            [
                Worktree("/hub", "1111", "main", True),
                Worktree("/hub/.claude/worktrees/feat-a\nb", "2222", None, False),
                Worktree("/hub/locked", "3333", "fix/x", False),
                Worktree("/hub/gone", "4444", None, False, prunable=True),
            ],
            list_worktrees(client, "/hub"),
        )
        self.assertEqual([["git", "-C", "/hub", "--no-optional-locks", "worktree", "list", "--porcelain", "-z"]], calls)

    def test_a_listing_git_refuses_raises_rather_than_reading_no_worktrees(self) -> None:
        client, _ = answering("", 128, "fatal: not a git repository")
        with self.assertRaises(GitError) as raised:
            list_worktrees(client, "/nowhere")
        self.assertEqual((128, "not_repository"), (raised.exception.returncode, raised.exception.kind))

    def listing_on(self, version: GitResult | GitError) -> tuple[GitError, list[list[str]]]:
        """The error a listing raises where `worktree list` refuses `-z` as Git before 2.36 does, and `git version`
        answers `version`."""
        calls: list[list[str]] = []

        def run(command: Sequence[str], timeout: float) -> GitResult:
            calls.append(list(command))
            if "version" in command:
                if isinstance(version, GitError):
                    raise version
                return version
            return GitResult(129, "", "error: unknown switch `z'\nusage: git worktree list [<options>]\n")

        with self.assertRaises(GitError) as raised:
            list_worktrees(GitClient(run), "/hub")
        return raised.exception, calls

    def test_a_git_older_than_2_36_is_named_with_the_version_the_listing_needs_never_read_without_z(self) -> None:
        for printed, found in {
            "git version 2.34.1\n": "2.34.1",
            "git version 2.35.9 (Apple Git-130)\n": "2.35.9",
            "git version 2.31.1.windows.1\n": "2.31.1",
        }.items():
            with self.subTest(printed):
                error, calls = self.listing_on(GitResult(0, printed, ""))
                self.assertEqual(f"git worktree list -z needs Git 2.36 or newer; found {found}", str(error))
                self.assertEqual((129, "git"), (error.returncode, error.kind))
                self.assertEqual("error: unknown switch `z'\nusage: git worktree list [<options>]\n", error.stderr)
                self.assertEqual(["git", "-C", "/hub", "--no-optional-locks", "version"], calls[1])
                self.assertEqual(2, len(calls), "nothing read the listing in another form")

    def test_a_listing_that_fails_on_a_git_with_z_or_of_a_version_unread_raises_git_s_own_failure(self) -> None:
        answers: dict[str, GitResult | GitError] = {
            "2.36": GitResult(0, "git version 2.36.0\n", ""),
            "later": GitResult(0, "git version 2.56.1\n", ""),
            "no version printed": GitResult(0, "git version unknown\n", ""),
            "version fails": GitResult(1, "", "fatal: no\n"),
            "version cannot run": GitError("git did not finish", kind="timeout"),
        }
        for name, version in answers.items():
            with self.subTest(name):
                error, _calls = self.listing_on(version)
                self.assertTrue(str(error).startswith("error: unknown switch `z'"), error)
                self.assertEqual(129, error.returncode)

    def test_a_listing_git_could_not_run_asks_no_version(self) -> None:
        calls: list[list[str]] = []

        def run(command: Sequence[str], timeout: float) -> GitResult:
            calls.append(list(command))
            raise GitError("git worktree did not finish within 300 seconds", kind="timeout")

        with self.assertRaises(GitError) as raised:
            list_worktrees(GitClient(run), "/hub")
        self.assertEqual("timeout", raised.exception.kind)
        self.assertEqual(1, len(calls))


class WorktreeListingCutShortTests(unittest.TestCase):
    def test_a_worktree_listing_whose_last_field_no_nul_ends_is_refused(self) -> None:
        listing = "worktree /a\0HEAD " + "1" * 40 + "\0branch refs/heads/main\0\0worktree /b"
        client, _calls = answering(listing)
        with self.assertRaises(GitError) as raised:
            list_worktrees(client, "/a")
        self.assertTrue(str(raised.exception).startswith("git worktree printed a listing this cannot read: "))


class ChangeTests(RepositoryTestCase):
    def test_an_untracked_file_counts_whatever_status_show_untracked_files_says(self) -> None:
        self.git(self.repository, "config", "status.showUntrackedFiles", "no")
        (self.repository / "draft.txt").write_text("draft\n", encoding="utf-8")
        self.assertEqual("", self.git(self.repository, "status", "--porcelain"), "the setting hides the draft")
        self.assertEqual([Change("??", "draft.txt")], changes(GitClient(), self.repository))
        self.assertEqual(1, changed_paths(GitClient(), self.repository))

    def test_an_untracked_sidecar_macos_writes_is_no_change_and_any_other_dot_underscore_file_is(self) -> None:
        (self.repository / "docs").mkdir()
        (self.repository / "docs" / "guide.md").write_text("guide\n", encoding="utf-8")
        for sidecar in ("._README.md", "._docs", "docs/._guide.md"):
            (self.repository / sidecar).write_bytes(SIDECAR_BYTES)
        (self.repository / "._alone.md").write_bytes(SIDECAR_BYTES)
        (self.repository / "._plain.md").write_text("plain text, long enough to hold a header\n", encoding="utf-8")
        (self.repository / "plain.md").write_text("plain\n", encoding="utf-8")
        expected = [
            Change("??", "._alone.md"),
            Change("??", "._plain.md"),
            Change("??", "docs/"),
            Change("??", "plain.md"),
        ]
        self.assertEqual(expected, changes(GitClient(), self.repository))
        self.assertEqual(4, changed_paths(GitClient(), self.repository))
        # Read from a folder below the top, whose paths git still gives from the top.
        self.assertEqual(expected, changes(GitClient(), self.repository / "docs"))

    def test_untracked_files_are_git_s_untracked_names_but_the_sidecars_macos_writes(self) -> None:
        (self.repository / "docs").mkdir()
        (self.repository / "docs" / "guide.md").write_text("guide\n", encoding="utf-8")
        for sidecar in ("._README.md", "._docs", "docs/._guide.md"):
            (self.repository / sidecar).write_bytes(SIDECAR_BYTES)
        (self.repository / "._alone.md").write_bytes(SIDECAR_BYTES)
        (self.repository / "draft notes.md").write_text("draft\n", encoding="utf-8")
        expected = ["._alone.md", "docs/guide.md", "draft notes.md"]
        self.assertEqual(expected, untracked_files(GitClient(), self.repository))
        # Read from a folder below the top, whose paths git still gives from the top.
        self.assertEqual(expected, untracked_files(GitClient(), self.repository / "docs"))

    def test_an_untracked_ds_store_finder_wrote_is_no_change_to_either_listing_and_any_other_is(self) -> None:
        # Finder's header, written out rather than taken from ds_store, as Finder writes one into each folder it opens.
        finders = b"\x00\x00\x00\x01Bud1" + b"\x00" * 16
        (self.repository / ".DS_Store").write_bytes(finders)
        (self.repository / "own").mkdir()
        (self.repository / "own" / ".DS_Store").write_bytes(b"my own notes, long enough to hold a header\n")
        (self.repository / "plain.md").write_text("plain\n", encoding="utf-8")
        self.assertEqual([Change("??", "own/"), Change("??", "plain.md")], changes(GitClient(), self.repository))
        self.assertEqual(["own/.DS_Store", "plain.md"], untracked_files(GitClient(), self.repository))
        # Read from a folder below the top, whose paths git still gives from the top.
        self.assertEqual(["own/.DS_Store", "plain.md"], untracked_files(GitClient(), self.repository / "own"))

    def test_untracked_files_lists_what_each_pathspec_matches_read_from_the_top_but_the_sidecars(self) -> None:
        (self.repository / "src" / "deep").mkdir(parents=True)
        for name in ("App.cs", "src/Lib.cs", "src/deep/Inner.cs", "src/notes.txt", "src/._Lib.cs"):
            (self.repository / name).write_bytes(SIDECAR_BYTES if "._" in name else b"class A {}\n")
        expected = ["App.cs", "src/Lib.cs", "src/deep/Inner.cs"]
        self.assertEqual(expected, untracked_files(GitClient(), self.repository, "*.cs"))
        # Read from a folder below the top, the pathspec still matches from the top.
        self.assertEqual(expected, untracked_files(GitClient(), self.repository / "src", "*.cs"))
        self.assertEqual([*expected, "src/notes.txt"], untracked_files(GitClient(), self.repository, "*.cs", "*.txt"))

    def test_an_untracked_folder_holding_only_sidecars_is_a_change_to_status_and_none_to_the_file_listing(self) -> None:
        # The sidecar's file is ignored, so the folder holds no untracked file but the sidecar. Status names the
        # folder, never the sidecar, so `changes` keeps it, failing closed; `untracked_files` names the sidecar itself
        # and drops it.
        (self.repository / ".gitignore").write_text("output.bin\n", encoding="utf-8")
        self.git(self.repository, "add", ".gitignore")
        self.git(self.repository, "commit", "-q", "-m", "ignore the build output")
        (self.repository / "build").mkdir()
        (self.repository / "build" / "output.bin").write_text("output\n", encoding="utf-8")
        (self.repository / "build" / "._output.bin").write_bytes(SIDECAR_BYTES)
        self.assertEqual([Change("??", "build/")], changes(GitClient(), self.repository))
        self.assertEqual([], untracked_files(GitClient(), self.repository))

    def test_untracked_files_runs_one_listing_from_the_top_when_no_name_could_be_a_sidecar(self) -> None:
        client, calls = answering("a.md\0b c.md\0")
        self.assertEqual(["a.md", "b c.md"], untracked_files(client, "/checkout"))
        listing = ["ls-files", "-z", "--others", "--exclude-standard", "--full-name", "--", ":(top)"]
        self.assertEqual([["git", "-C", "/checkout", NO_OPTIONAL_LOCKS, *listing]], calls)

    def test_a_checkout_whose_top_cannot_be_read_keeps_every_untracked_name(self) -> None:
        # A dirty check must never come out cleaner because the filter could not run: each listing keeps its sidecars.
        (self.repository / "README.md").write_text("changed\n", encoding="utf-8")
        (self.repository / "._README.md").write_bytes(SIDECAR_BYTES)
        real = GitClient().runner

        def run(command: Sequence[str], timeout: float) -> GitResult:
            if "rev-parse" in command:
                return GitResult(128, "", "fatal: not a git repository\n")
            return real(command, timeout)

        client = GitClient(run)
        self.assertEqual([Change(" M", "README.md"), Change("??", "._README.md")], changes(client, self.repository))
        self.assertEqual(["._README.md"], untracked_files(client, self.repository))

    def test_a_sidecar_committed_by_mistake_is_still_a_change(self) -> None:
        (self.repository / "._README.md").write_bytes(SIDECAR_BYTES)
        self.git(self.repository, "add", "._README.md")
        self.assertEqual([Change("A ", "._README.md")], changes(GitClient(), self.repository))

    def test_a_rename_is_one_change_naming_the_path_it_came_from(self) -> None:
        self.git(self.repository, "mv", "README.md", "MOVED.md")
        (self.repository / "untracked.txt").write_text("new\n", encoding="utf-8")
        self.assertEqual(
            [Change("R ", "MOVED.md", "README.md"), Change("??", "untracked.txt")],
            changes(GitClient(), self.repository),
        )
        self.assertEqual(2, changed_paths(GitClient(), self.repository))

    def test_the_path_a_rename_came_from_is_never_read_as_an_entry_of_its_own(self) -> None:
        (self.repository / "!! ignored.txt").write_text("content\n", encoding="utf-8")
        self.git(self.repository, "add", "!! ignored.txt")
        self.git(self.repository, "commit", "-q", "-m", "a name like an ignored entry")
        self.git(self.repository, "mv", "!! ignored.txt", "renamed.txt")
        (self.repository / ".gitignore").write_text("*.log\n", encoding="utf-8")
        (self.repository / "build.log").write_text("log\n", encoding="utf-8")
        found = changes(GitClient(), self.repository, "--ignored=matching")
        self.assertEqual(["build.log"], [change.path for change in found if change.code == "!!"])
        self.assertIn(Change("R ", "renamed.txt", "!! ignored.txt"), found)

    def test_reading_a_checkout_never_writes_its_index(self) -> None:
        # A file whose timestamp moved but whose content did not: a status with optional locks refreshes its index
        # entry and writes the index back under its lock.
        readme = self.repository / "README.md"
        moved = readme.stat().st_mtime + 5
        os.utime(readme, (moved, moved))
        index = self.repository / ".git" / "index"
        before = hashlib.sha256(index.read_bytes()).hexdigest()
        self.assertEqual(0, changed_paths(GitClient(), self.repository))
        self.assertEqual(before, hashlib.sha256(index.read_bytes()).hexdigest())
        self.git(self.repository, "status", "--porcelain")
        self.assertNotEqual(before, hashlib.sha256(index.read_bytes()).hexdigest(), "a plain status writes it")

    def test_a_checkout_git_cannot_read_raises_rather_than_counting_no_changes(self) -> None:
        broken = self.root / "broken"
        broken.mkdir()
        (broken / ".git").write_text(f"gitdir: {self.root / 'gone'}\n", encoding="utf-8")
        with self.assertRaises(GitError) as raised:
            changed_paths(GitClient(), broken)
        self.assertIsNotNone(raised.exception.returncode)

    def test_a_status_listing_cut_short_is_refused_never_read_as_fewer_changes(self) -> None:
        # A rename's entry is followed by the path it came from; a listing that ends before it, or whose last field
        # no NUL ends, is not git's whole answer.
        for listing in ("R  new.md\0", "?? a.txt\0?? b.txt", "R  new.md\0old.md"):
            client, _calls = answering(listing)
            with self.subTest(listing=listing), self.assertRaises(GitError) as raised:
                changes(client, "/checkout")
            self.assertTrue(str(raised.exception).startswith("git status printed a listing this cannot read: "))

    def test_an_untracked_listing_cut_short_is_refused_never_read_as_fewer_files(self) -> None:
        # A last name no NUL ends is not git's whole answer: it may be the start of a longer name.
        for listing in ("a.md\0b", "a.md"):
            client, _calls = answering(listing)
            with self.subTest(listing=listing), self.assertRaises(GitError) as raised:
                untracked_files(client, "/checkout")
            self.assertTrue(str(raised.exception).startswith("git ls-files printed a listing this cannot read: "))

    def test_status_runs_with_its_named_untracked_mode_and_no_optional_locks(self) -> None:
        client, calls = answering("")
        changes(client, "/checkout", "--ignored=matching")
        self.assertEqual(
            [
                [
                    "git",
                    "-C",
                    "/checkout",
                    "--no-optional-locks",
                    "status",
                    "--porcelain",
                    "-z",
                    "--untracked-files=normal",
                    "--ignored=matching",
                ]
            ],
            calls,
        )
