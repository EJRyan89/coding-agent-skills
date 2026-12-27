"""Regression tests for the one listing of a checkout's changes against a commit that never writes the checkout's
index."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import private_folder
import working_tree_changes
from git_client import GitClient, GitError, GitResult, subprocess_runner
from test_folder_walk import reached, recording
from test_permission_denial import makes_file_links
from working_tree_changes import NO_REFRESH, Change, changed_since

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}


class RepositoryTestCase(unittest.TestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="working tree changes "))).resolve()
        self.repository = self.root / "a repository"
        self.git(self.root, "init", "-q", "-b", "main", str(self.repository))
        self.write("text.txt", b"text\n")
        self.write("binary.bin", b"x\0y")
        self.write("other.txt", b"other\n")
        self.git(self.repository, "add", ".")
        self.commit("base")

    def git(self, directory: Path, *arguments: str) -> str:
        return subprocess.run(
            ["git", "-C", str(directory), *arguments], capture_output=True, text=True, encoding="utf-8", check=True
        ).stdout.strip()

    def commit(self, message: str) -> str:
        self.git(self.repository, "commit", "-q", "-m", message)
        return self.git(self.repository, "rev-parse", "HEAD")

    def write(self, name: str, content: bytes) -> Path:
        path = self.repository / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def git_entry(self, name: str) -> str:
        """The index's entry of the file as `git update-index --cacheinfo` takes it: its mode, object, and path."""
        mode, object_name, _ = self.git(self.repository, "ls-files", "--stage", "--", name).split(maxsplit=2)
        return f"{mode},{object_name},{name}"

    def touch(self, *names: str) -> None:
        """Move each file's modification time, its content unchanged, so its index entry no longer matches its
        stat data. Windows' os.utime cannot set a link's own times, so there a link's index entry is written again
        with no stat data, which matches nothing."""
        for name in names:
            path = self.repository / name
            if sys.platform == "win32" and path.is_symlink():
                self.git(self.repository, "update-index", "--cacheinfo", self.git_entry(name))
                continue
            moved = path.lstat().st_mtime + 7
            if os.utime in os.supports_follow_symlinks:
                os.utime(path, (moved, moved), follow_symlinks=False)
            else:
                os.utime(path, (moved, moved))

    def index(self) -> bytes:
        return (self.repository / ".git" / "index").read_bytes()

    def listed(self, commit: str = "HEAD", *pathspecs: str) -> list[Change]:
        """The changes since `commit`, checking that reading them left the index's bytes as they were."""
        before = self.index()
        found = changed_since(GitClient(), self.repository, commit, *pathspecs)
        self.assertEqual(before, self.index(), "the listing wrote the index")
        return found

    def refreshing(self, commit: str = "HEAD") -> list[str]:
        """What git's own refreshing read lists, the reference the listing matches: it writes the index."""
        listed = self.git(self.repository, "diff", "--name-only", "--no-renames", commit, "--")
        untracked = self.git(self.repository, "ls-files", "--others", "--exclude-standard")
        return sorted({*listed.splitlines(), *untracked.splitlines()} - {""})


class UnchangedFileTests(RepositoryTestCase):
    def test_a_touched_unchanged_text_or_binary_file_is_not_listed_and_the_index_is_not_written(self) -> None:
        self.touch("text.txt", "binary.bin")
        # The stat-dirty shape the plain no-refresh read lists, which the listing settles by content.
        raw = self.git(self.repository, *NO_REFRESH, "diff", "--name-only", "HEAD", "--")
        self.assertEqual(["binary.bin", "text.txt"], sorted(raw.splitlines()))
        self.assertEqual([], self.listed())

    def test_a_plain_working_tree_diff_writes_the_index_the_listing_leaves(self) -> None:
        self.touch("text.txt")
        before = self.index()
        self.git(self.repository, "--no-optional-locks", "diff", "--name-only", "HEAD", "--")
        self.assertNotEqual(before, self.index(), "the refreshing read rewrites the index")

    def test_a_file_whose_line_endings_the_clean_filter_removes_is_not_listed(self) -> None:
        self.write(".gitattributes", b"*.txt text eol=lf\n")
        self.git(self.repository, "add", ".gitattributes")
        self.commit("attributes")
        self.write("text.txt", b"text\r\n")
        self.assertEqual([], self.refreshing())
        self.assertEqual([], self.listed())

    @LINKABLE
    def test_a_touched_unchanged_link_is_not_listed_and_its_target_is_not_what_is_hashed(self) -> None:
        (self.repository / "link").symlink_to("text.txt")
        self.git(self.repository, "add", "link")
        self.commit("link")
        self.touch("link")
        self.assertEqual([], self.listed())
        (self.repository / "link").unlink()
        (self.repository / "link").symlink_to("other.txt")
        self.assertEqual([Change("M", "link")], self.listed())

    @LINKABLE
    def test_a_touched_unchanged_link_leading_outside_is_settled_from_its_text_with_nothing_outside_reached(
        self,
    ) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "target.txt").write_bytes(b"outside\n")
        link = self.repository / "link"
        link.symlink_to(outside / "target.txt")
        self.git(self.repository, "add", "link")
        self.commit("link")
        self.touch("link")
        touched: list[tuple[str, bool]] = []
        with recording(touched):
            self.assertEqual([], self.listed())
        self.assertEqual([], reached(touched, [link], outside))

    @LINKABLE
    def test_a_touched_unchanged_link_is_settled_by_the_text_git_stores_whatever_its_form(self) -> None:
        # Git stores `./`, a repeated separator, and a trailing one as the link holds them, and a separator as `/`,
        # which Windows gives back as `\\`.
        links = {
            "dotted": "./text.txt",
            "nested": "folder/inner.txt",
            "doubled": "folder//inner.txt",
            "ended": "folder/",
        }
        self.write("folder/inner.txt", b"inner\n")
        for name, target in links.items():
            os.symlink(target, self.repository / name)  # noqa: PTH211 - Path would rewrite the text
        self.git(self.repository, "add", ".")
        self.commit("links")
        self.touch(*links)
        self.assertEqual([], self.listed())

    def test_a_link_s_text_is_hashed_with_the_separators_git_stores(self) -> None:
        for separator, text, stored in (("\\", "docs\\a.md", b"docs/a.md"), ("/", "docs\\a.md", b"docs\\a.md")):
            with self.subTest(separator=separator), mock.patch.object(os, "sep", separator):
                self.assertEqual(stored, working_tree_changes.stored_link_text(text))


# What each file of a conversion test holds as its commit's object, and as the file is given to rewrite its line ends.
CRLF, LF, MIXED = b"a\r\nb\r\n", b"a\nb\n", b"a\r\nb\n"
OBJECTS = {"crlf": CRLF, "lf": LF, "mixed": MIXED}


class ConversionTests(RepositoryTestCase):
    """A file's line-ending conversion, which git's own diff leaves off where the index's object already holds CRLF."""

    def store(self, files: dict[str, bytes], attributes: bytes, settings: dict[str, str]) -> None:
        """Commit each of `files` as its bytes, then the attributes, and check each file out again under `settings`,
        so its bytes are the ones git writes under them."""
        for name, content in files.items():
            self.write(name, content)
        self.git(self.repository, "-c", "core.autocrlf=false", "add", ".")
        self.commit("objects")
        self.write(".gitattributes", attributes)
        self.git(self.repository, "add", ".gitattributes")
        self.commit("attributes")
        for name, value in settings.items():
            self.git(self.repository, "config", name, value)
        for name in files:
            (self.repository / name).unlink()
        self.git(self.repository, "checkout", "-q", "--", *files)

    def as_git_lists(self) -> list[str]:
        """The paths the listing names, checked against git's refreshing read, which writes the index, so it is asked
        last."""
        found = [change.path for change in self.listed()]
        self.assertEqual(self.refreshing(), found)
        return found

    def status(self) -> set[str]:
        listed = self.git(self.repository, "status", "--porcelain", "-z", "--untracked-files=no")
        return {entry[2:].strip() for entry in listed.split("\0") if entry}

    def test_each_conversion_lists_a_file_as_git_s_refreshing_read_does_whatever_line_ends_its_object_holds(
        self,
    ) -> None:
        # Under a conversion git decides by itself, an object holding CRLF is left as it is, so only a real edit is
        # listed; under one an attribute orders, git lists such a file however little it changed.
        rewritten = {"crlf to lf", "mixed to crlf", "mixed to lf"}
        edited = {"crlf edited", "lf edited", "mixed edited"}
        ordered = {f"{held} {done}" for held in ("crlf", "mixed") for done in ("touched", "undone", "to crlf", "to lf")}
        cases: dict[str, tuple[bytes, dict[str, str], set[str]]] = {
            "none": (b"", {"core.autocrlf": "false"}, rewritten | edited | {"lf to crlf"}),
            "autocrlf": (b"", {"core.autocrlf": "true"}, rewritten | edited),
            "input": (b"", {"core.autocrlf": "input"}, rewritten | edited),
            "text=auto": (b"* text=auto\n", {"core.autocrlf": "false"}, rewritten | edited),
            "text=auto eol=crlf": (b"* text=auto eol=crlf\n", {"core.autocrlf": "false"}, rewritten | edited),
            "text": (b"* text\n", {"core.autocrlf": "false"}, ordered | edited),
            "text eol=crlf": (b"* text eol=crlf\n", {"core.autocrlf": "false"}, ordered | edited),
        }
        for number, (name, (attributes, settings, expected)) in enumerate(cases.items()):
            with self.subTest(name):
                self.repository = self.root / f"conversion {number}"
                self.git(self.root, "init", "-q", "-b", "main", str(self.repository))
                actions = ("touched", "edited", "undone", "to crlf", "to lf")
                files = {f"{held} {done}": content for held, content in OBJECTS.items() for done in actions}
                self.store(files, attributes, settings)
                for held in OBJECTS:
                    kept = (self.repository / f"{held} undone").read_bytes()
                    self.write(f"{held} undone", b"an edit\n")
                    self.write(f"{held} undone", kept)
                    self.write(f"{held} edited", kept.replace(b"b", b"c"))
                    self.write(f"{held} to crlf", CRLF)
                    self.write(f"{held} to lf", LF)
                self.touch(*files)
                found = set(self.as_git_lists())
                self.assertEqual(expected, found)
                # git status also names a file whose new line ends give another size but the same object.
                self.assertLessEqual(found, self.status())
                self.assertLessEqual(self.status() - found, {"lf to crlf", "lf to lf"})

    def test_a_path_another_conversion_applies_to_as_well_is_listed_only_when_edited(self) -> None:
        cases = {
            "ident": (b"*.x ident\n", b"$Id$\r\nb\r\n"),
            "encoding": (b"*.x working-tree-encoding=UTF-16LE\n", CRLF),
            "filter": (b"*.x filter=swap\n", CRLF),
            "no diff": (b"*.x -diff\n", CRLF),
        }
        for number, (name, (attributes, content)) in enumerate(cases.items()):
            with self.subTest(name):
                self.repository = self.root / f"attribute {number}"
                self.git(self.root, "init", "-q", "-b", "main", str(self.repository))
                settings = {"core.autocrlf": "true", "filter.swap.clean": "tr xy ab", "filter.swap.smudge": "tr ab xy"}
                self.store({"kept.x": content, "edited.x": content}, attributes, settings)
                path = self.repository / "edited.x"
                path.write_bytes(path.read_bytes() * 2)
                self.touch("kept.x", "edited.x")
                self.assertEqual(["edited.x"], self.as_git_lists())

    def test_a_staged_line_ending_change_is_read_by_the_index_s_object_as_git_reads_it(self) -> None:
        # The commit holds LF and the index CRLF, as a merge or an add with the conversion off leaves it, so git reads
        # the file as CRLF and the change is real.
        self.write("text.txt", b"text\r\n")
        self.git(self.repository, "-c", "core.autocrlf=false", "add", "text.txt")
        self.git(self.repository, "config", "core.autocrlf", "true")
        self.touch("text.txt")
        self.assertEqual(["text.txt"], self.as_git_lists())

    def test_a_conversion_git_is_told_to_refuse_as_lossy_does_not_fail_the_listing(self) -> None:
        self.store({"mixed.txt": MIXED, "lf.txt": LF}, b"* text\n", {"core.safecrlf": "true"})
        self.write("lf.txt", MIXED)
        self.touch("mixed.txt", "lf.txt")
        self.assertEqual([Change("M", "mixed.txt")], self.listed())

    def test_a_link_checked_out_as_a_file_is_listed_only_when_edited(self) -> None:
        # Where core.symlinks is off, as on a Windows account that may make none, git writes a link's text to a file.
        self.git(self.repository, "config", "core.symlinks", "false")
        self.write("kept", b"text.txt")
        self.write("edited", b"text.txt")
        for name in ("kept", "edited"):
            stored = self.git(self.repository, "hash-object", "-w", "--no-filters", "--", name)
            self.git(self.repository, "update-index", "--add", "--cacheinfo", f"120000,{stored},{name}")
        self.commit("links")
        self.write("edited", b"other.txt")
        self.touch("kept", "edited")
        self.assertEqual(["edited"], self.as_git_lists())


class CopiedIndexTests(RepositoryTestCase):
    """The throwaway copy of the index the listing settles a moved file by."""

    def held(self) -> dict[str, bytes]:
        """Each file of the repository's git directory, by its path."""
        folder = self.repository / ".git"
        return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}

    def test_the_listing_leaves_every_file_of_the_git_directory_as_it_was_and_runs_no_hook(self) -> None:
        for name, setting in (("whole", "false"), ("split", "true")):
            with self.subTest(name):
                self.git(self.repository, "config", "core.splitIndex", setting)
                self.git(self.repository, "update-index", "--force-write-index")
                hook = self.write(".git/hooks/post-index-change", b"#!/bin/sh\ntouch .git/ran\n")
                hook.chmod(0o755)
                self.write("text.txt", b"an edit no object holds, " + name.encode())
                self.touch("text.txt", "binary.bin", "other.txt")
                before = self.held()
                self.assertEqual(name == "split", any("sharedindex" in path for path in before))
                self.assertEqual([Change("M", "text.txt")], self.listed())
                self.assertEqual(before, self.held())

    def test_a_file_system_monitor_is_never_asked_about_the_copy(self) -> None:
        # The checkout's own diff asks it, as any git command there does.
        self.write(
            ".git/monitor",
            b"#!/bin/sh\necho \"${GIT_INDEX_FILE:-the checkout}\" >> .git/asked\nprintf 'token\\0/\\0'\n",
        ).chmod(0o755)
        self.git(self.repository, "config", "core.fsmonitor", ".git/monitor")
        self.write("other.txt", b"edited\n")
        self.touch("text.txt", "other.txt")
        self.assertEqual([Change("M", "other.txt")], self.listed())
        asked = (self.repository / ".git" / "asked").read_text(encoding="utf-8").splitlines()
        self.assertEqual({"the checkout"}, set(asked))

    def test_a_sparse_index_stores_no_object_and_a_file_outside_its_folders_is_settled(self) -> None:
        for name in ("in/a.txt", "out/kept.txt", "out/edited.txt"):
            self.write(name, b"text\r\n")
        self.git(self.repository, "-c", "core.autocrlf=false", "add", ".")
        self.commit("folders")
        self.git(self.repository, "config", "core.autocrlf", "true")
        self.git(self.repository, "sparse-checkout", "set", "--cone", "--sparse-index", "in")
        self.assertIn("out/", self.git(self.repository, "ls-files", "--sparse").splitlines())
        self.write("in/a.txt", b"edited\r\n")
        self.write("out/kept.txt", b"text\r\n")
        self.write("out/edited.txt", b"another\r\n")
        before = self.held()
        self.assertEqual([Change("M", "in/a.txt"), Change("M", "out/edited.txt")], self.listed())
        self.assertEqual(before, self.held())

    def test_a_checkout_whose_index_another_git_holds_is_listed(self) -> None:
        self.write("other.txt", b"edited\n")
        self.touch("text.txt", "other.txt")
        lock = self.write(".git/index.lock", b"another git's")
        self.assertEqual([Change("M", "other.txt")], self.listed())
        self.assertEqual(b"another git's", lock.read_bytes())

    def test_a_checkout_with_no_index_yet_lists_each_file_as_deleted_and_untracked(self) -> None:
        self.git(self.repository, "rm", "-rq", "--cached", ".")
        (self.repository / ".git" / "index").unlink()
        listed = changed_since(GitClient(), self.repository, "HEAD")
        self.assertFalse((self.repository / ".git" / "index").exists())
        self.assertEqual({"D", "?"}, {change.status for change in listed if change.path == "text.txt"})
        self.assertEqual(set(self.refreshing()), {change.path for change in listed if change.status == "D"})

    def test_an_edit_of_the_same_size_made_as_the_index_was_written_is_listed(self) -> None:
        # The file keeps the time and size its entry records, and only the index's own time, no later than the file's,
        # tells git to compare its content: a copy with a later time would read the entry as unchanged.
        for name, value in (("core.checkStat", "minimal"), ("core.trustctime", "false")):
            self.git(self.repository, "config", name, value)
        path = self.repository / "text.txt"
        moment = 1_700_000_000
        os.utime(path, (moment, moment))
        self.git(self.repository, "add", "text.txt")
        path.write_bytes(b"TEXT\n")
        os.utime(path, (moment, moment))
        os.utime(self.repository / ".git" / "index", (moment, moment))
        self.assertEqual([Change("M", "text.txt")], self.listed())

    def test_a_worktree_s_own_index_is_the_one_read(self) -> None:
        other = self.root / "another worktree"
        self.git(self.repository, "worktree", "add", "-q", "--detach", str(other))
        path = other / "text.txt"
        os.utime(path, (1_700_000_000, 1_700_000_000))
        (other / "other.txt").write_bytes(b"staged\n")
        self.git(other, "add", "other.txt")
        os.utime(other / "other.txt", (1_700_000_000, 1_700_000_000))
        self.assertEqual([Change("M", "other.txt")], changed_since(GitClient(), other, "HEAD"))

    def test_an_isolated_client_is_refused_before_git_starts(self) -> None:
        # Its first diff would run isolated and the commands on the copy not.
        client = GitClient(isolated=True)
        with (
            mock.patch.object(client, "run", side_effect=AssertionError("git started")),
            self.assertRaisesRegex(TypeError, "^changed_since takes no isolated GitClient: "),
        ):
            changed_since(client, self.repository, "HEAD")

    def test_an_index_that_cannot_be_copied_fails_the_listing_with_why(self) -> None:
        self.touch("text.txt")
        refused = OSError(5, "a stated fault")
        with (
            mock.patch.object(private_folder, "temporary_directory", side_effect=refused),
            self.assertRaises(GitError) as raised,
        ):
            changed_since(GitClient(), self.repository, "HEAD")
        self.assertEqual(f"the checkout's index cannot be copied: {refused}", str(raised.exception))
        self.assertEqual("execution", raised.exception.kind)


class BatchTests(RepositoryTestCase):
    def test_touched_files_are_settled_by_one_command_and_no_unchanged_one_is_listed(self) -> None:
        self.write("changed.txt", b"before\n")
        self.git(self.repository, "add", ".")
        self.commit("changed")
        self.write("changed.txt", b"after\n")
        self.touch("text.txt", "binary.bin", "other.txt")
        calls: list[list[str]] = []

        def run(
            command: Sequence[str],
            timeout: float,
            *,
            input_bytes: bytes | None = None,
            index_file: Path | None = None,
        ) -> GitResult:
            calls.append(list(command))
            return subprocess_runner(command, timeout, input_bytes=input_bytes, index_file=index_file)

        with mock.patch.object(working_tree_changes, "subprocess_runner", side_effect=run):
            self.assertEqual([Change("M", "changed.txt")], self.listed())
        self.assertEqual(1, sum("update-index" in call for call in calls), calls)

    def test_however_many_and_long_the_paths_no_command_outgrows_a_command_line_and_each_is_hashed_once_in_order(
        self,
    ) -> None:
        for count in (1, 300):
            paths = [f"{'folder/' * 24}{number:04}.cs" for number in range(count)]
            answers = {
                # The copied index, whose listing names the last file alone as one git would store otherwise.
                "--cached": f":100644 100644 {'1' * 40} {'2' * 40} M\0{paths[-1]}\0",
                "diff": "".join(f":100644 100644 {'1' * 40} {'0' * 40} M\0{path}\0" for path in paths),
                "ls-files": "",
                "rev-parse": "/checkout\n",
                "update-index": "",
            }
            hashed: list[str] = []

            def run(
                command: Sequence[str],
                timeout: float,
                *,
                input_bytes: bytes | None = None,
                index_file: Path | None = None,
                answers: dict[str, str] = answers,
                hashed: list[str] = hashed,
            ) -> GitResult:
                self.assertLess(len(subprocess.list2cmdline(command)), 32_767)
                if input_bytes is not None:
                    hashed += input_bytes.decode("utf-8").split("\0")[:-1]
                return GitResult(0, next(answer for word, answer in answers.items() if word in command), "")

            with (
                self.subTest(count),
                mock.patch.object(working_tree_changes, "_kind", return_value="file"),
                mock.patch.object(working_tree_changes, "_copy_index"),
                mock.patch.object(working_tree_changes, "subprocess_runner", side_effect=run),
            ):
                found = changed_since(GitClient(run, input_runner=run), "/checkout", "HEAD")
                self.assertEqual([Change("M", paths[-1])], found)
                self.assertEqual(paths, hashed)


class ChangedFileTests(RepositoryTestCase):
    def test_each_kind_of_change_is_listed_as_git_s_refreshing_read_lists_it(self) -> None:
        self.write("text.txt", b"text\nmore\n")
        (self.repository / "other.txt").unlink()
        self.write("staged.txt", b"staged\n")
        self.git(self.repository, "add", "staged.txt")
        self.write("untracked.txt", b"untracked\n")
        self.write("ignored.log", b"log\n")
        self.write(".git/info/exclude", b"*.log\n")
        found = self.listed()
        self.assertEqual(
            [
                Change("D", "other.txt"),
                Change("A", "staged.txt"),
                Change("M", "text.txt"),
                Change("?", "untracked.txt"),
            ],
            found,
        )
        self.assertEqual(self.refreshing(), [change.path for change in found])

    def test_an_untracked_sidecar_macos_writes_is_no_change_and_any_other_dot_underscore_file_is(self) -> None:
        # The AppleDouble header and the bytes after it, as macOS writes a sidecar on a FAT or exFAT volume.
        sidecar = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"
        self.write("._text.txt", sidecar)
        self.assertEqual([], self.listed())
        self.write("._alone.txt", sidecar)
        self.assertEqual([Change("?", "._alone.txt")], self.listed())

    def test_an_untracked_ds_store_finder_wrote_is_no_change_and_any_other_file_of_that_name_is(self) -> None:
        # Finder's header, written out rather than taken from ds_store.
        self.write(".DS_Store", bytes((0, 0, 0, 1)) + b"Bud1" + bytes(16))
        self.assertEqual([], self.listed())
        self.write("own/.DS_Store", b"my own notes, long enough to hold a header")
        self.assertEqual([Change("?", "own/.DS_Store")], self.listed())

    def test_from_a_folder_below_the_top_both_listings_read_each_pathspec_from_the_top(self) -> None:
        self.write("src/kept.cs", b"class A {}\n")
        self.git(self.repository, "add", ".")
        self.commit("source")
        self.write("src/kept.cs", b"class B {}\n")
        self.write("new.cs", b"class C {}\n")
        self.write("src/new.cs", b"class D {}\n")
        self.write("src/notes.txt", b"notes\n")
        found = changed_since(GitClient(), self.repository / "src", "HEAD", "*.cs")
        self.assertEqual([Change("?", "new.cs"), Change("M", "src/kept.cs"), Change("?", "src/new.cs")], found)

    @unittest.skipIf(
        sys.platform == "win32", "Windows checkouts set core.fileMode false, so git reads no executable bit"
    )
    def test_a_mode_change_alone_is_listed(self) -> None:
        (self.repository / "text.txt").chmod(0o755)
        self.assertEqual([Change("M", "text.txt")], self.listed())

    def test_a_change_made_since_a_commit_and_changed_back_is_not_listed_against_that_commit(self) -> None:
        base = self.git(self.repository, "rev-parse", "HEAD")
        self.write("text.txt", b"committed\n")
        self.write("other.txt", b"kept\n")
        self.git(self.repository, "add", ".")
        self.commit("branch")
        self.write("text.txt", b"text\n")
        self.touch("other.txt")
        self.assertEqual(["other.txt"], self.refreshing(base))
        self.assertEqual([Change("M", "other.txt")], self.listed(base))

    def test_pathspecs_limit_the_listing(self) -> None:
        self.write("text.txt", b"changed\n")
        self.write("other.txt", b"changed\n")
        self.write("new.cs", b"class A {}\n")
        self.write("new.txt", b"new\n")
        self.assertEqual([Change("?", "new.cs")], self.listed("HEAD", "*.cs"))
        self.assertEqual(
            [Change("?", "new.txt"), Change("M", "other.txt"), Change("M", "text.txt")], self.listed("HEAD", "*.txt")
        )

    @unittest.skipIf(sys.platform == "win32", "Windows refuses a file name that holds a line break or a quote")
    def test_a_name_holding_any_character_a_line_or_its_quoting_gives_a_meaning_is_read_and_hashed_whole(self) -> None:
        # No line of git's --stdin-paths holds a line break, and git reads one that starts with a quote as quoted and
        # takes a carriage return off its end.
        names = [
            "line\nbreak.txt",
            "-dash.txt",
            '"quoted".txt',
            "back\\slash\\n.txt",
            "return\r",
            " spaced ",
            "caf\u00e9",
        ]
        for name in names:
            self.write(name, name.encode("utf-8"))
        self.git(self.repository, "add", ".")
        self.commit("odd names")
        self.touch(*names)
        self.assertEqual([], self.listed())
        for name in names:
            self.write(name, b"changed\n")
        self.touch(*names)
        self.assertEqual([Change("M", name) for name in sorted(names)], self.listed())

    def test_a_tracked_file_replaced_by_a_folder_is_listed_without_being_hashed(self) -> None:
        (self.repository / "text.txt").unlink()
        (self.repository / "text.txt").mkdir()
        self.write("text.txt/inner.txt", b"inner\n")
        found = self.listed()
        self.assertIn("text.txt", [change.path for change in found])

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO")
    def test_a_tracked_file_replaced_by_a_fifo_is_listed_without_being_opened(self) -> None:
        (self.repository / "text.txt").unlink()
        os.mkfifo(self.repository / "text.txt")  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        self.assertIn("text.txt", [change.path for change in self.listed()])


class SubmoduleTests(RepositoryTestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        inner = self.root / "inner"
        self.git(self.root, "init", "-q", "-b", "main", str(inner))
        (inner / "inner.txt").write_text("inner\n", encoding="utf-8")
        self.git(inner, "add", "inner.txt")
        self.git(inner, "commit", "-q", "-m", "inner")
        self.git(self.repository, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(inner), "sub")
        self.commit("submodule")
        self.sub = self.repository / "sub"

    def test_an_unchanged_or_touched_submodule_is_not_listed(self) -> None:
        self.assertEqual([], self.listed())
        self.touch("sub", "sub/inner.txt")
        self.assertEqual([], self.listed())

    def test_a_submodule_with_an_edit_inside_is_listed_as_git_lists_it(self) -> None:
        (self.sub / "inner.txt").write_text("edited\n", encoding="utf-8")
        self.assertEqual(["sub"], self.refreshing())
        self.assertEqual([Change("M", "sub")], self.listed())

    def test_a_submodule_at_another_commit_is_listed_and_never_hashed(self) -> None:
        (self.sub / "more.txt").write_text("more\n", encoding="utf-8")
        self.git(self.sub, "add", "more.txt")
        self.git(self.sub, "commit", "-q", "-m", "moved")
        # The stat-dirty shape: equal modes, status M, the working tree's object unnamed.
        raw = self.git(self.repository, *NO_REFRESH, "diff", "--raw", "--no-abbrev", "HEAD", "--")
        self.assertRegex(raw, r"^:160000 160000 [0-9a-f]+ 0+ M\tsub$")
        self.assertEqual([Change("M", "sub")], self.listed())


def answering(answers: dict[str, GitResult]) -> tuple[GitClient, list[list[str]]]:
    """A client whose runner records each command and answers it by its subcommand."""
    calls: list[list[str]] = []

    def run(command: Sequence[str], timeout: float, *, input_bytes: bytes | None = None) -> GitResult:
        calls.append(list(command))
        name = next(word for word in command[1:] if word in answers)
        return answers[name]

    return GitClient(run, input_runner=run), calls


class FailureTests(unittest.TestCase):
    ZERO = "0" * 40

    def test_the_listing_names_its_no_refresh_setting_before_diff_and_reads_each_pathspec_from_the_top(self) -> None:
        client, calls = answering({"diff": GitResult(0, "", ""), "ls-files": GitResult(0, "", "")})
        self.assertEqual([], changed_since(client, "/checkout", "base", "*.py"))
        self.assertEqual(
            [
                [
                    "git",
                    "-C",
                    "/checkout",
                    *NO_REFRESH,
                    "diff",
                    "--raw",
                    "-z",
                    "--no-abbrev",
                    "--no-renames",
                    "base",
                    "--",
                    ":(top)*.py",
                ],
                [
                    "git",
                    "-C",
                    "/checkout",
                    "--no-optional-locks",
                    "ls-files",
                    "-z",
                    "--others",
                    "--exclude-standard",
                    "--full-name",
                    "--",
                    ":(top)*.py",
                ],
            ],
            calls,
        )

    def test_a_record_that_does_not_read_as_git_s_raw_form_raises_rather_than_being_guessed_at(self) -> None:
        for record in (":100644 100644 abc M\0a\0", "M\0a\0", ":100644 100644 abc def M\0", ":1 2 abc def M\0a\0"):
            with self.subTest(record):
                client, _ = answering({"diff": GitResult(0, record, ""), "ls-files": GitResult(0, "", "")})
                with self.assertRaises(GitError) as raised:
                    changed_since(client, "/checkout", "base")
                self.assertIn("diff record", str(raised.exception))

    def test_a_listing_cut_short_in_its_last_path_raises_rather_than_listing_the_path_it_was_cut_to(self) -> None:
        whole = f":100644 100644 {'1' * 40} {'2' * 40} M\0src/kept.py\0"
        for listing in (whole[:-1], whole + f":100644 100644 {'1' * 40} {'2' * 40} M\0src/cut"):
            with self.subTest(listing):
                client, _ = answering({"diff": GitResult(0, listing, ""), "ls-files": GitResult(0, "", "")})
                with self.assertRaises(GitError) as raised:
                    changed_since(client, "/checkout", "base")
                self.assertIn("git diff printed a listing this cannot read", str(raised.exception))

    def test_a_submodule_entry_in_the_unhashed_shape_is_kept_and_nothing_is_hashed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            # A regular file where the submodule's folder was, so only the mode can keep it from being hashed.
            (Path(folder) / "sub").write_text("not a checkout\n", encoding="utf-8")
            record = f":160000 160000 {'1' * 40} {self.ZERO} M\0sub\0"
            client, calls = answering({"diff": GitResult(0, record, ""), "ls-files": GitResult(0, "", "")})
            self.assertEqual([Change("M", "sub")], changed_since(client, folder, "base"))
            self.assertEqual(
                ["diff", "ls-files"], [next(w for w in call if w in {"diff", "ls-files"}) for call in calls]
            )

    @LINKABLE
    def test_a_record_below_a_link_leading_out_of_the_checkout_is_kept_and_nothing_outside_is_reached(self) -> None:
        # git lists no such record itself; a record that names one anyway is a change, never a read outside.
        with tempfile.TemporaryDirectory() as folder:
            top, outside = Path(folder).resolve() / "checkout", Path(folder).resolve() / "outside"
            top.mkdir()
            outside.mkdir()
            (outside / "a.txt").write_text("a\n", encoding="utf-8")
            (top / "out").symlink_to(outside, target_is_directory=True)
            record = f":100644 100644 {'1' * 40} {self.ZERO} M\0out/a.txt\0"
            client, calls = answering(
                {
                    "diff": GitResult(0, record, ""),
                    "ls-files": GitResult(0, "", ""),
                    "rev-parse": GitResult(0, f"{top}\n", ""),
                }
            )
            touched: list[tuple[str, bool]] = []
            with recording(touched):
                self.assertEqual([Change("M", "out/a.txt")], changed_since(client, top, "base"))
            self.assertEqual([], reached(touched, [top / "out"], outside))
            self.assertNotIn("hash-object", [word for call in calls for word in call])

    @LINKABLE
    def test_a_stat_dirty_link_whose_text_cannot_be_read_is_kept_and_nothing_is_hashed(self) -> None:
        # Windows' os.readlink raises ValueError for a reparse point that is neither a symbolic link nor a junction,
        # beside the OSError any platform raises for a link it cannot read. Neither settles that the link is
        # unchanged, so the record stays listed, failing closed, as folder_walk keeps such a point.
        for raised in (PermissionError(13, "denied"), ValueError("not a symbolic link")):
            with self.subTest(type(raised).__name__), tempfile.TemporaryDirectory() as folder:
                top = Path(folder).resolve()
                (top / "link").symlink_to("target")
                record = f":120000 120000 {'1' * 40} {self.ZERO} M\0link\0"
                client, calls = answering(
                    {
                        "diff": GitResult(0, record, ""),
                        "ls-files": GitResult(0, "", ""),
                        "rev-parse": GitResult(0, f"{top}\n", ""),
                    }
                )
                with mock.patch.object(os, "readlink", side_effect=raised):
                    self.assertEqual([Change("M", "link")], changed_since(client, top, "base"))
                self.assertNotIn("hash-object", [word for call in calls for word in call])

    def test_a_file_git_cannot_read_fails_the_listing(self) -> None:
        refused = GitResult(128, "", 'error: open("a.txt"): Permission denied')
        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.object(working_tree_changes, "_copy_index"),
            mock.patch.object(working_tree_changes, "subprocess_runner", return_value=refused),
        ):
            (Path(folder) / "a.txt").write_text("a\n", encoding="utf-8")
            record = f":100644 100644 {'1' * 40} {self.ZERO} M\0a.txt\0"
            client, _ = answering(
                {
                    "diff": GitResult(0, record, ""),
                    "ls-files": GitResult(0, "", ""),
                    "rev-parse": GitResult(0, f"{folder}\n", ""),
                }
            )
            with self.assertRaises(GitError) as raised:
                changed_since(client, folder, "base")
            self.assertEqual(128, raised.exception.returncode)
