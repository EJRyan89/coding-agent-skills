"""Regression tests for the one test of whether a file a reader may find absent is there."""

from __future__ import annotations

import errno
import os
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import file_presence
import folder_walk
import path_containment
import path_keys
from file_presence import (
    MISSING,
    NotADirectory,
    NotAFile,
    is_directory,
    is_occupied,
    is_present,
    is_there,
    link_to_nothing_on,
    matching,
    own_entry,
    read_regular,
    read_regular_text,
    refusal_reason,
    require,
)
from path_keys import path_order
from test_path_keys import comparing_paths_as_windows
from test_permission_denial import makes_file_links

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}


def link_directory(target: Path, link: Path) -> None:
    """A real link to a directory: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def link_directory_to_nothing(target: Path, link: Path) -> None:
    """A real link to the folder `target`, which nothing is at: Windows makes a junction only to a folder that is there,
    so the folder is made for the link and removed once the link leads to it."""
    target.mkdir()
    link_directory(target, link)
    target.rmdir()


# The errno values Python gives a directory and an invalid argument on Windows and on Linux alike, written out so the
# refusal is held to them, not to the constants it uses.
EISDIR = 21
EINVAL = 22
ENOTDIR = 20


def stat_answers(failure: OSError, *, failed_follow: bool) -> Callable[..., os.stat_result]:
    """A stand-in for Path.stat that raises `failure` from the stat through links when `failed_follow`, and otherwise
    answers that stat "not found" and raises `failure` from the stat of the link itself."""

    def answer(follow_symlinks: bool = True) -> os.stat_result:
        if follow_symlinks and not failed_follow:
            raise FileNotFoundError(errno.ENOENT, "missing")
        raise failure

    return answer


class FilePresenceTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_a_file_is_present_and_nothing_is_absent(self) -> None:
        path = self.root / "settings.json"
        self.assertFalse(is_present(path))
        path.write_text("{}", encoding="utf-8")
        self.assertTrue(is_present(path))

    def test_a_directory_in_the_file_place_is_refused_as_an_os_error_naming_it(self) -> None:
        path = self.root / "settings.json"
        path.mkdir()
        with self.assertRaises(NotAFile) as raised:
            is_present(path)
        self.assertIsInstance(raised.exception, OSError)
        self.assertEqual(str(path), raised.exception.filename)
        self.assertEqual("not a file", raised.exception.strerror)
        self.assertEqual(EISDIR, raised.exception.errno)

    def test_a_caller_choosing_files_among_entries_reads_something_else_as_no_file_and_a_failed_stat_still_raises(
        self,
    ) -> None:
        folder = self.root / "notes.md"
        folder.mkdir()
        self.assertFalse(is_present(folder, other_is_absent=True))
        self.assertFalse(is_present(self.root / "missing.md", other_is_absent=True))
        (self.root / "file.md").write_text("", encoding="utf-8")
        self.assertTrue(is_present(self.root / "file.md", other_is_absent=True))
        with self.assertRaises(NotAFile):
            is_present(folder, other_is_absent=False)
        failure = PermissionError(errno.EACCES, "denied")
        with mock.patch.object(Path, "stat", side_effect=failure), self.assertRaises(OSError) as raised:
            is_present(folder, other_is_absent=True)
        self.assertIs(failure, raised.exception)

    def test_a_missing_folder_above_the_file_is_absent(self) -> None:
        self.assertFalse(is_present(self.root / "missing" / "settings.json"))

    @LINKABLE
    def test_a_link_to_nothing_reads_as_missing_and_occupies_its_place(self) -> None:
        # Nothing can be read through the link, so every reader answers as for a missing path; a writer asking
        # is_occupied still finds the link, so it never creates the link's target. The wording is written out.
        path = self.root / "settings.json"
        target = self.root / "gone.json"
        path.symlink_to(target)
        self.assertFalse(is_present(path))
        self.assertFalse(is_directory(path))
        self.assertEqual("is missing", refusal_reason(path))
        self.assertEqual("is missing", refusal_reason(path, folder=True))
        with self.assertRaises(LookupError) as raised:
            require(path, LookupError, "gone", "the subject")
        self.assertEqual(("gone",), raised.exception.args)
        self.assertFalse(is_there(path))
        self.assertTrue(is_occupied(path))
        self.assertFalse(os.path.lexists(target))

    def test_a_stat_that_fails_with_anything_but_not_found_reaches_the_caller(self) -> None:
        path = self.root / "settings.json"
        path.write_text("{}", encoding="utf-8")
        # Every error a stat raises that is not "nothing is there", generated from the errno catalogue the stat can
        # answer with, so a new reading of absence fails a row.
        failures = [
            PermissionError(errno.EACCES, "denied"),
            PermissionError(errno.EPERM, "not permitted"),
            OSError(errno.EIO, "input/output error"),
            OSError(errno.ELOOP, "too many levels of symbolic links"),
            OSError(errno.ENAMETOOLONG, "file name too long"),
            OSError(errno.EINVAL, "invalid argument"),
        ]
        for failure in failures:
            for followed in (True, False):
                with self.subTest(failure=failure, follow_symlinks=followed):
                    # The stat of the link itself is made only after the stat through it answered "not found", as for
                    # a link to nothing.
                    with (
                        mock.patch.object(Path, "stat", side_effect=stat_answers(failure, failed_follow=followed)),
                        self.assertRaises(OSError) as raised,
                    ):
                        is_present(path)
                    self.assertIs(failure, raised.exception)

    def test_only_not_found_and_a_file_above_read_as_absent(self) -> None:
        for absent in (
            FileNotFoundError(errno.ENOENT, "missing"),
            NotADirectoryError(errno.ENOTDIR, "not a directory"),
        ):
            with (
                self.subTest(error=absent),
                mock.patch.object(Path, "stat", side_effect=absent),
            ):
                self.assertFalse(is_present(self.root / "settings.json"))
        (self.root / "file").write_text("", encoding="utf-8")
        self.assertFalse(is_present(self.root / "file" / "settings.json"))

    def test_a_path_holding_a_nul_is_refused_as_an_os_error_not_read_as_absent(self) -> None:
        for path in (Path("a\0b"), self.root / "settings\0.json"):
            with self.subTest(path=path), self.assertRaises(OSError) as raised:
                is_present(path)
            self.assertEqual(EINVAL, raised.exception.errno)
            self.assertEqual("the path holds a NUL character, which no file name holds", raised.exception.strerror)
            self.assertEqual(str(path), raised.exception.filename)
            self.assertNotIsInstance(raised.exception, NotAFile)

    def test_a_path_whose_link_stat_answers_where_its_target_is_missing_reads_as_missing(self) -> None:
        # The stat a link to nothing gives on every platform, Windows included: the target is missing, the link
        # itself is there.
        path = self.root / "settings.json"
        link = os.stat_result((0o120777, 0, 0, 1, 0, 0, 0, 0, 0, 0))

        def answer(follow_symlinks: bool = True) -> os.stat_result:
            if follow_symlinks:
                raise FileNotFoundError(errno.ENOENT, "missing")
            return link

        with mock.patch.object(Path, "stat", side_effect=answer) as made:
            self.assertFalse(is_present(path))
            self.assertEqual("is missing", refusal_reason(path))
            self.assertTrue(is_occupied(path))
        # The link's own stat is made, so one that fails reaches the caller rather than reading as nothing there.
        self.assertIn(mock.call(follow_symlinks=False), made.call_args_list)


# Each stat error that is not "nothing is there", the rows FilePresenceTests raises, so every helper is held to them.
STAT_FAILURES = (
    PermissionError(errno.EACCES, "denied"),
    PermissionError(errno.EPERM, "not permitted"),
    OSError(errno.EIO, "input/output error"),
    OSError(errno.ELOOP, "too many levels of symbolic links"),
    OSError(errno.ENAMETOOLONG, "file name too long"),
    OSError(errno.EINVAL, "invalid argument"),
)
HELPERS = (is_present, is_directory, is_there, is_occupied)


class DirectoryTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_a_folder_is_a_directory_and_nothing_is_absent(self) -> None:
        path = self.root / "rules"
        self.assertFalse(is_directory(path))
        self.assertFalse(is_directory(self.root / "missing" / "rules"))
        path.mkdir()
        self.assertTrue(is_directory(path))

    def test_a_file_in_the_folder_place_is_refused_as_an_os_error_naming_it(self) -> None:
        path = self.root / "rules"
        path.write_text("", encoding="utf-8")
        with self.assertRaises(NotADirectory) as raised:
            is_directory(path)
        self.assertEqual(
            (ENOTDIR, "not a directory", str(path)),
            (raised.exception.errno, raised.exception.strerror, raised.exception.filename),
        )
        # A NotADirectoryError is what the stat raises for a file above the path, which reads as absent.
        self.assertNotIsInstance(raised.exception, NotADirectoryError)
        self.assertFalse(is_directory(path / "below"))
        # A caller choosing folders among other entries reads the file as no folder, and a failed stat still raises.
        self.assertFalse(is_directory(path, other_is_absent=True))
        (self.root / "folder").mkdir()
        self.assertTrue(is_directory(self.root / "folder", other_is_absent=True))
        failure = PermissionError(errno.EACCES, "denied")
        with mock.patch.object(Path, "stat", side_effect=failure), self.assertRaises(OSError) as raised_stat:
            is_directory(path, other_is_absent=True)
        self.assertIs(failure, raised_stat.exception)

    def test_a_link_to_nothing_is_no_folder_and_occupies_its_place(self) -> None:
        path = self.root / "rules"
        link = os.stat_result((0o120777, 0, 0, 1, 0, 0, 0, 0, 0, 0))

        def answer(follow_symlinks: bool = True) -> os.stat_result:
            if follow_symlinks:
                raise FileNotFoundError(errno.ENOENT, "missing")
            return link

        with mock.patch.object(Path, "stat", side_effect=answer):
            self.assertFalse(is_directory(path))
            self.assertEqual("is missing", refusal_reason(path, folder=True))
            self.assertTrue(is_occupied(path))


class OccupiedTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_a_file_or_a_folder_occupies_its_place_and_nothing_does_not(self) -> None:
        self.assertFalse(is_occupied(self.root / "entry"))
        self.assertFalse(is_occupied(self.root / "missing" / "entry"))
        (self.root / "file").write_text("", encoding="utf-8")
        (self.root / "folder").mkdir()
        self.assertTrue(is_occupied(self.root / "file"))
        self.assertTrue(is_occupied(self.root / "folder"))
        self.assertFalse(is_occupied(self.root / "file" / "entry"))

    def test_the_entry_itself_is_answered_in_one_look_and_none_only_where_nothing_is(self) -> None:
        file = self.root / "file"
        file.write_text("", encoding="utf-8")
        entry = own_entry(file)
        assert entry is not None
        self.assertTrue(os.path.samestat(entry, file.lstat()))
        for absent in (self.root / "missing", file / "entry"):
            self.assertIsNone(own_entry(absent))
        link = os.stat_result((0o120777, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        with mock.patch.object(Path, "stat", return_value=link) as made:
            self.assertIs(link, own_entry(file))
        made.assert_called_once_with(follow_symlinks=False)
        with mock.patch.object(Path, "stat", side_effect=PermissionError("denied")), self.assertRaises(PermissionError):
            own_entry(file)

    def test_the_place_is_read_without_following_a_link(self) -> None:
        with mock.patch.object(
            Path, "stat", return_value=os.stat_result((0o120777, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        ) as made:
            self.assertTrue(is_occupied(self.root / "entry"))
        made.assert_called_once_with(follow_symlinks=False)


class ThereTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_a_file_a_folder_or_something_else_is_there_and_nothing_is_not(self) -> None:
        (self.root / "file").write_text("", encoding="utf-8")
        (self.root / "folder").mkdir()
        self.assertTrue(is_there(self.root / "file"))
        self.assertTrue(is_there(self.root / "folder"))
        self.assertFalse(is_there(self.root / "missing"))
        self.assertFalse(is_there(self.root / "file" / "below"))
        pipe = os.stat_result((0o010644, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        with mock.patch.object(Path, "stat", return_value=pipe):
            self.assertTrue(is_there(self.root / "pipe"))

    def test_a_link_to_nothing_is_not_there_for_a_reader_though_it_occupies_its_place(self) -> None:
        link = os.stat_result((0o120777, 0, 0, 1, 0, 0, 0, 0, 0, 0))

        def answer(follow_symlinks: bool = True) -> os.stat_result:
            if follow_symlinks:
                raise FileNotFoundError(errno.ENOENT, "missing")
            return link

        with mock.patch.object(Path, "stat", side_effect=answer):
            self.assertFalse(is_there(self.root / "entry"))
            self.assertTrue(is_occupied(self.root / "entry"))


class LinkToNothingOnTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_a_path_with_no_link_to_nothing_along_it_answers_none(self) -> None:
        (self.root / "folder").mkdir()
        self.assertIsNone(link_to_nothing_on(self.root / "folder"))
        self.assertIsNone(link_to_nothing_on(self.root / "folder" / "new" / "deeper"))
        self.assertIsNone(link_to_nothing_on(self.root / "missing" / "below"))

    @LINKABLE
    def test_the_first_link_to_nothing_along_the_path_as_given_is_named(self) -> None:
        link = self.root / "link"
        link.symlink_to(self.root / "nowhere", target_is_directory=True)
        self.assertEqual(link, link_to_nothing_on(link))
        self.assertEqual(link, link_to_nothing_on(link / "below" / "deeper"))
        (self.root / "folder").mkdir()
        through = self.root / "through"
        through.symlink_to(self.root / "folder", target_is_directory=True)
        (self.root / "folder" / "inner").symlink_to(self.root / "gone", target_is_directory=True)
        self.assertEqual(through / "inner", link_to_nothing_on(through / "inner" / "run"))
        self.assertIsNone(link_to_nothing_on(through / "run"))
        # Resolving takes a `..` after a missing part by name alone, then follows the link after it.
        self.assertEqual(self.root / "link", link_to_nothing_on(self.root / "missing" / ".." / "link" / "out"))

    @unittest.skipIf(sys.platform == "win32", "Windows takes a `..` as text before it follows a link")
    def test_a_dot_dot_after_a_link_to_a_folder_leaves_the_folder_it_leads_to(self) -> None:
        # As resolving does, never the link's own folder.
        (self.root / "folder" / "sub").mkdir(parents=True)
        (self.root / "deep").symlink_to(self.root / "folder" / "sub", target_is_directory=True)
        (self.root / "folder" / "dang").symlink_to(self.root / "gone", target_is_directory=True)
        self.assertEqual(
            Path(os.path.realpath(self.root / "folder")) / "dang",
            link_to_nothing_on(self.root / "deep" / ".." / "dang"),
        )

    def test_a_dot_dot_after_a_link_to_a_folder_is_taken_as_resolving_takes_it(self) -> None:
        # Linux and macOS resolve `deep/..` through the link, to its target's parent; Windows normalizes the path
        # first, so `deep/..` is `deep`'s own folder. A real link on each platform, a junction on Windows, which needs
        # no privilege: the walk names `x` exactly when resolving the path leads through it.
        root = path_containment.resolved_path(self.root)
        (root / "folder" / "sub").mkdir(parents=True)
        link_directory(root / "folder" / "sub", root / "deep")
        link_directory_to_nothing(root / "nowhere", root / "x")
        path = root / "deep" / ".." / "x" / "out"
        through_x = path_containment.within(path_containment.resolved_path(path), root / "nowhere")
        self.assertEqual(root / "x" if through_x else None, link_to_nothing_on(path))

    def test_a_dot_dot_after_a_link_is_taken_by_name_where_resolving_normalizes_first(self) -> None:
        # Windows' resolving normalizes a path before it follows any link, as ntpath.realpath does; with it, `deep/..`
        # is the folder holding `deep`, and the link to nothing `x` there is found.
        root = path_containment.resolved_path(self.root)
        (root / "folder" / "sub").mkdir(parents=True)
        link_directory(root / "folder" / "sub", root / "deep")
        link_directory_to_nothing(root / "nowhere", root / "x")

        def normalizing_first(path: Path) -> Path:
            return Path(os.path.realpath(os.path.normpath(path)))

        with mock.patch.object(file_presence, "resolved_path", normalizing_first):
            self.assertEqual(root / "x", link_to_nothing_on(root / "deep" / ".." / "x" / "out"))

    def test_a_stat_that_fails_reaches_the_caller(self) -> None:
        failure = PermissionError(errno.EACCES, "denied")
        with mock.patch.object(Path, "stat", side_effect=failure), self.assertRaises(PermissionError):
            link_to_nothing_on(self.root / "entry")


class RefusalReasonTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "file").write_text("", encoding="utf-8")
        (self.root / "folder").mkdir()

    def test_each_cause_is_named_and_only_nothing_there_is_missing(self) -> None:
        # The wording is written out, not taken from the module, so a changed refusal fails here.
        cases = [
            ("file", False, None),
            ("folder", True, None),
            ("absent", False, "is missing"),
            ("absent", True, "is missing"),
            ("folder", False, "is not a file"),
            ("file", True, "is not a folder"),
        ]
        for name, folder, expected in cases:
            with self.subTest(name=name, folder=folder):
                self.assertEqual(expected, refusal_reason(self.root / name, folder=folder))
        self.assertEqual("is missing", MISSING)

    def test_a_stat_that_fails_is_named_with_its_reason_never_as_missing(self) -> None:
        for folder in (False, True):
            with (
                self.subTest(folder=folder),
                mock.patch.object(Path, "stat", side_effect=PermissionError(errno.EACCES, "denied")),
            ):
                self.assertEqual("cannot be examined: denied", refusal_reason(self.root / "file", folder=folder))

    def test_require_raises_the_callers_error_naming_each_cause_and_passes_the_right_kind(self) -> None:
        require(self.root / "file", LookupError, "gone", "the file")
        require(self.root / "folder", LookupError, "gone", "the folder", folder=True)
        cases = [
            ("absent", False, "gone"),
            ("folder", False, "the subject is not a file"),
            ("file", True, "the subject is not a folder"),
        ]
        for name, folder, message in cases:
            with self.subTest(name=name, folder=folder), self.assertRaises(LookupError) as raised:
                require(self.root / name, LookupError, "gone", "the subject", folder=folder)
            self.assertEqual((message,), raised.exception.args)
        with (
            mock.patch.object(Path, "stat", side_effect=PermissionError(errno.EACCES, "denied")),
            self.assertRaises(LookupError) as raised,
        ):
            require(self.root / "file", LookupError, "gone", "the subject")
        self.assertEqual(("the subject cannot be examined: denied",), raised.exception.args)


class ReadRegularTests(unittest.TestCase):
    READERS: tuple[Callable[[Path], bytes | str], ...] = (read_regular, read_regular_text)

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "record.json"

    def test_the_bytes_are_as_stored_and_the_text_reads_each_line_ending_as_a_newline(self) -> None:
        stored = "caf\u00e9\r\nsecond\rthird\n".encode()
        self.path.write_bytes(stored)
        self.assertEqual(stored, read_regular(self.path))
        self.assertEqual("caf\u00e9\nsecond\nthird\n", read_regular_text(self.path))

    def test_text_that_is_not_utf_8_raises_the_decode_error(self) -> None:
        self.path.write_bytes(b"\xff")
        with self.assertRaises(UnicodeDecodeError):
            read_regular_text(self.path)

    def test_a_missing_file_raises_the_reads_own_error(self) -> None:
        for reader in self.READERS:
            with self.subTest(reader=reader.__name__), self.assertRaises(FileNotFoundError):
                reader(self.path)

    def assert_refused_before_it_is_opened(self) -> None:
        for reader in self.READERS:
            with (
                self.subTest(reader=reader.__name__),
                mock.patch.object(Path, "open", side_effect=AssertionError("opened")),
                mock.patch.object(Path, "read_bytes", side_effect=AssertionError("opened")),
                mock.patch.object(Path, "read_text", side_effect=AssertionError("opened")),
                self.assertRaises(NotAFile) as raised,
            ):
                reader(self.path)
            self.assertEqual(str(self.path), raised.exception.filename)

    def test_a_folder_is_refused_before_it_is_opened(self) -> None:
        self.path.mkdir()
        self.assert_refused_before_it_is_opened()

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO to put in a file's place")
    def test_a_fifo_is_refused_before_it_is_opened(self) -> None:
        os.mkfifo(self.path)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        self.assert_refused_before_it_is_opened()


class EveryHelperTests(unittest.TestCase):
    def test_a_stat_that_fails_with_anything_but_not_found_reaches_the_caller_of_every_helper(self) -> None:
        for helper in HELPERS:
            for failure in STAT_FAILURES:
                with (
                    self.subTest(helper=helper.__name__, failure=failure),
                    mock.patch.object(Path, "stat", side_effect=failure),
                    self.assertRaises(OSError) as raised,
                ):
                    helper(Path("entry"))
                self.assertIs(failure, raised.exception)

    def test_only_not_found_and_a_file_above_read_as_absent_by_every_helper(self) -> None:
        for helper in HELPERS:
            for absent in (
                FileNotFoundError(errno.ENOENT, "missing"),
                NotADirectoryError(errno.ENOTDIR, "not a directory"),
            ):
                with (
                    self.subTest(helper=helper.__name__, error=absent),
                    mock.patch.object(Path, "stat", side_effect=absent),
                ):
                    self.assertFalse(helper(Path("entry")))

    def test_a_path_holding_a_nul_is_refused_by_every_helper(self) -> None:
        for helper in HELPERS:
            with self.subTest(helper=helper.__name__), self.assertRaises(OSError) as raised:
                helper(Path("a\0b"))
            self.assertEqual(EINVAL, raised.exception.errno)


# The glob patterns the repository lists folders with, each matched over a tree that holds a hidden file, a name a
# bracket and a question mark tell apart, a nested folder, and a file whose name is one of the folders'.
MATCHED_PATTERNS = (
    "*",
    "*.py",
    "**/*",
    "**/*.py",
    "*/SKILL.md",
    "**/scripts/*",
    "sub/*",
    "s?b/*.py",
    "[ab].*",
    "**/deep/*.py",
    "*.y*ml",
)
TREE = (
    "a.py",
    "b.txt",
    ".hidden.py",
    "ci.yaml",
    "sub/c.py",
    "sub/SKILL.md",
    "sub/deep/d.py",
    "sub/scripts/e.py",
    "other/SKILL.md",
    "other/scripts/deep/f.py",
)


class MatchingTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in TREE:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text("", encoding="utf-8")

    def test_it_matches_what_path_glob_matches_in_a_folder_it_can_list(self) -> None:
        for pattern in MATCHED_PATTERNS:
            with self.subTest(pattern=pattern):
                self.assertEqual(sorted(self.root.glob(pattern), key=path_order), matching(self.root, pattern))

    def test_a_listing_has_one_order_on_every_platform(self) -> None:
        ordered = ["local/SKILL.md", "local/Zeta.md", "local/alpha.md", "local/references/steps.md", "local-two/A.md"]
        tree = self.root / "ordered"
        for name in ordered:
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            (tree / name).write_text("", encoding="utf-8")
        with comparing_paths_as_windows():
            found = matching(tree, "**/*.md")
            entries = file_presence.listed(tree / "local")
        self.assertEqual(ordered, [path.relative_to(tree).as_posix() for path in found])
        self.assertEqual(["SKILL.md", "Zeta.md", "alpha.md", "references"], [path.name for path in entries])

    def test_two_names_the_file_system_keeps_apart_are_two_matches(self) -> None:
        # Windows' path comparison lowers the Kelvin sign to k, while NTFS and Linux's file systems keep the sign and K
        # apart. macOS's default APFS folds the sign to k as well, so it holds one file; the folder's own listing is
        # the answer, and each name it holds is one match.
        folder = self.root / "kelvin"
        folder.mkdir()
        kelvin = "\u212a.dll"
        for name in (kelvin, "K.dll"):
            (folder / name).write_text("", encoding="utf-8")
        held = sorted(path.name for path in folder.iterdir())
        self.assertEqual(held, sorted(path.name for path in matching(folder, "*.dll")))
        self.assertEqual(len(held), len(matching(self.root, "**/*.dll")))
        if not path_keys.folds_case(folder):
            self.assertEqual(sorted([kelvin, "K.dll"]), held)

    def test_a_name_in_another_case_matches_where_its_folder_s_file_system_folds_case_whatever_the_platform(
        self,
    ) -> None:
        # Path.glob and fnmatch fold case on Windows alone; a folder's own file system decides instead, so NTFS and
        # macOS's default APFS match Notes.MD for *.md and a case-sensitive file system does not. Each folder of a
        # pattern is asked of the names it lists: here only the folder holding the files gives the answer named, and
        # every other folder the opposite one.
        folder = self.root / "notes"
        folder.mkdir()
        (folder / "Notes.MD").write_text("", encoding="utf-8")
        (folder / "plain.md").write_text("", encoding="utf-8")
        for folds, expected in ((True, ["Notes.MD", "plain.md"]), (False, ["plain.md"])):
            with (
                self.subTest(folds=folds),
                mock.patch.dict(path_keys._FOLDS_CASE, clear=True),
                mock.patch.object(
                    path_keys,
                    "_asked_folds_case",
                    side_effect=lambda directory, folds=folds: folds if Path(directory).name == "notes" else not folds,
                ),
            ):
                self.assertEqual(expected, [path.name for path in matching(folder, "*.md")])
                self.assertEqual(expected, [path.name for path in matching(self.root, "notes/*.md")])
                self.assertEqual(expected, [path.name for path in matching(self.root, "**/notes/*.md")])

    def test_nothing_at_the_folder_matches_nothing_and_something_else_is_refused(self) -> None:
        self.assertEqual([], matching(self.root / "missing", "*"))
        self.assertEqual([], matching(self.root / "a.py" / "below", "*"))
        with self.assertRaises(NotADirectory):
            matching(self.root / "a.py", "*")

    def test_a_folder_it_cannot_list_raises_where_glob_would_match_nothing(self) -> None:
        # The folder itself, one a wildcard part enters, and one a `**` part enters, each by every pattern form.
        real = os.scandir
        for unreadable, pattern in (
            (self.root, "*.py"),
            (self.root / "sub", "*/SKILL.md"),
            (self.root / "sub" / "deep", "**/*.py"),
            (self.root / "other" / "scripts", "**/scripts/*"),
        ):
            failure = PermissionError(errno.EACCES, "denied", str(unreadable))

            def listing(path: Path, unreadable: Path = unreadable, failure: OSError = failure) -> object:
                if Path(path) == unreadable:
                    raise failure
                return real(path)

            with (
                self.subTest(folder=unreadable.relative_to(self.root).as_posix(), pattern=pattern),
                mock.patch.object(os, "scandir", side_effect=listing),
                self.assertRaises(PermissionError) as raised,
            ):
                matching(self.root, pattern)
            self.assertIs(failure, raised.exception)

    def test_a_stat_of_the_folder_that_fails_reaches_the_caller(self) -> None:
        for failure in STAT_FAILURES:
            with (
                self.subTest(failure=failure),
                mock.patch.object(Path, "stat", side_effect=failure),
                self.assertRaises(OSError) as raised,
            ):
                matching(self.root, "*")
            self.assertIs(failure, raised.exception)

    def test_a_skipped_folder_is_never_listed_and_one_it_cannot_list_elsewhere_still_raises(self) -> None:
        (self.root / "sub" / "node_modules" / "deep").mkdir(parents=True)
        (self.root / "sub" / "node_modules" / "deep" / "x.py").write_text("", encoding="utf-8")
        real = os.scandir

        def refusing(folder: Path) -> Any:
            def listing(path: Any = ".") -> Any:
                if Path(path) == folder:
                    raise PermissionError(errno.EACCES, "denied", str(folder))
                return real(path)

            return listing

        def skip(folder: Path) -> bool:
            return folder.name == "node_modules"

        with mock.patch.object(os, "scandir", refusing(self.root / "sub" / "node_modules" / "deep")):
            found = matching(self.root, "**/*.py", skip=skip)
            self.assertNotIn(self.root / "sub" / "node_modules" / "deep" / "x.py", found)
            self.assertIn(self.root / "sub" / "c.py", found)
            self.assertIn(self.root / "sub" / "node_modules", matching(self.root, "sub/*", skip=skip))
        with (
            mock.patch.object(os, "scandir", refusing(self.root / "sub" / "deep")),
            self.assertRaises(PermissionError),
        ):
            matching(self.root, "**/*.py", skip=skip)

    def test_a_double_star_lists_a_tree_nested_past_the_recursion_limit_rather_than_raising_recursion_error(
        self,
    ) -> None:
        # A file system's path limit stops a real tree this deep, so the listing below the root is stood in for: each
        # folder holds one folder, `d`, down past the interpreter's recursion limit, and the deepest holds `x.py`.
        depth = sys.getrecursionlimit() + 100
        real_scandir = os.scandir

        class Entry:
            def __init__(self, parent: str, name: str, *, folder: bool) -> None:
                self.name, self.path, self.folder = name, parent + os.sep + name, folder

            def is_dir(self, *, follow_symlinks: bool = True) -> bool:
                return self.folder

        class Listing(list[Entry]):
            def __enter__(self) -> Listing:
                return self

            def __exit__(self, *_: object) -> None:
                return None

        root = os.fspath(self.root)

        def scandir(path: Any = ".") -> Any:
            name = os.fspath(path)
            if not name.startswith(root):
                return real_scandir(path)
            level = name[len(root) :].count(os.sep)
            if level < depth:
                return Listing([Entry(os.fspath(path), "d", folder=True)])
            return Listing([Entry(os.fspath(path), "x.py", folder=False)])

        with mock.patch.object(os, "scandir", scandir):
            found = matching(self.root, "**/*.py")
        self.assertEqual([self.root.joinpath(*["d"] * depth, "x.py")], found)

    def test_a_pattern_it_cannot_read_alike_on_every_python_is_refused(self) -> None:
        for pattern in ("", "/abs", "a//b", "./a", "../a", "a/..", "**", "sub/**"):
            with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                matching(self.root, pattern)

    def test_a_refused_pattern_is_named_in_the_refusal(self) -> None:
        # A caller that reports the refusal names the pattern it never looked for, quoted as Python writes it.
        with self.assertRaises(ValueError) as raised:
            matching(self.root, "../a b")
        self.assertEqual("'../a b' is no relative glob pattern this reads", str(raised.exception))

    def test_a_pattern_one_platform_reads_as_more_than_names_below_the_folder_is_refused_on_every_platform(
        self,
    ) -> None:
        # A drive with its root, by either separator; a drive alone and a drive before a name, which Windows reads
        # from that drive's current folder; a root by a backslash; a network share by backslashes; and a backslash
        # inside a part, which Windows reads as a separator. POSIX reads each as names below the folder and Windows
        # does not, so each is refused on both, before the folder is examined: a missing folder refuses it too
        # rather than answering that nothing matched.
        for pattern in (
            "C:/Windows",
            "C:\\Windows",
            "C:",
            "C:x",
            "c:*.py",
            "\\abs",
            "\\\\server\\share\\x",
            "sub\\c.py",
        ):
            for folder in (self.root, self.root / "missing"):
                with (
                    self.subTest(pattern=pattern, folder=folder.name),
                    self.assertRaises(ValueError),
                ):
                    matching(folder, pattern)

    def test_a_part_windows_reads_as_other_than_one_name_in_its_folder_is_refused(self) -> None:
        # A drive before a character other than an ASCII letter, which pathlib reads as a drive; a stream of a file; a
        # NUL; a trailing dot or space, which Windows drops; and a device name, alone or before an extension, in any
        # part. Each is refused on every platform.
        for pattern in (
            "1:x",
            "_:x",
            "*:x",
            "a.txt:s",
            "sub/ab:stream",
            "a\0b",
            "foo.",
            "sub/foo ",
            "*.",
            "CON",
            "sub/nul.txt",
            "Com1.py",
        ):
            with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                matching(self.root, pattern)

    def test_a_part_spelling_a_short_alias_matches_only_a_name_the_listing_gives(self) -> None:
        # Windows may also open a long name by an 8.3 short alias, such as LONGFO~1, where the volume makes them. The
        # listing gives the long name alone, so the alias matches nothing on every platform, and only a part that
        # matches the long name finds it.
        (self.root / "Long folder name").mkdir()
        for pattern in ("LONGFO~1", "LONGFO~?", "longfo~1", "*~1"):
            with self.subTest(pattern=pattern):
                self.assertEqual([], matching(self.root, pattern))
        self.assertEqual([self.root / "Long folder name"], matching(self.root, "Long*"))

    def test_a_part_a_glob_class_reads_as_a_device_name_matches_only_names_the_listing_gives(self) -> None:
        # The form refuses a device name spelled out; a class or a wildcard that can also spell one, such as
        # [Nn][Uu][Ll] or co?, is read, since it matches other names too. Windows lists no device in a folder, so
        # there it matches only those other names; Linux and macOS list a file of a device's name like any other.
        (self.root / "cot").write_text("", encoding="utf-8")
        listed = sys.platform != "win32"
        if listed:
            for name in ("con", "nul"):
                (self.root / name).write_text("", encoding="utf-8")
        self.assertEqual([self.root / "nul"] if listed else [], matching(self.root, "[Nn][Uu][Ll]"))
        self.assertEqual([*([self.root / "con"] if listed else []), self.root / "cot"], matching(self.root, "co?"))

    def test_a_name_that_only_holds_a_device_name_or_a_dot_is_read(self) -> None:
        # A device name is the whole stem, so a name that holds one, or a dot that does not end it, is a name.
        for name in ("console.py", "nul_x.txt", "a.b.c", ".hidden"):
            (self.root / name).write_text("", encoding="utf-8")
            with self.subTest(name=name):
                self.assertEqual([self.root / name], matching(self.root, name))

    def test_below_a_link_to_nothing_nothing_is_listed_and_a_pattern_it_cannot_read_is_still_refused(self) -> None:
        # The stat a link to nothing gives on every platform, Windows included, as in FilePresenceTests.
        link = os.stat_result((0o120777, 0, 0, 1, 0, 0, 0, 0, 0, 0))

        def answer(follow_symlinks: bool = True) -> os.stat_result:
            if follow_symlinks:
                raise FileNotFoundError(errno.ENOENT, "missing")
            return link

        folder = self.root / "linked"
        with mock.patch.object(Path, "stat", side_effect=answer), mock.patch.object(os, "scandir") as listed:
            self.assertEqual([], matching(folder, "**/*.py"))
            with self.assertRaises(ValueError):
                matching(folder, "C:/x")
        listed.assert_not_called()

    @LINKABLE
    def test_a_double_star_enters_no_link_to_a_folder_but_a_wildcard_part_does(self) -> None:
        (self.root / "linked").symlink_to(self.root / "sub", target_is_directory=True)
        self.assertEqual(sorted(self.root.glob("**/c.py"), key=path_order), matching(self.root, "**/c.py"))
        self.assertIn(self.root / "linked" / "c.py", matching(self.root, "*/c.py"))


# The AppleDouble header, written out so the listings are held to the bytes macOS writes, not to the constant they use,
# and a sidecar's first bytes as macOS writes them on a FAT or exFAT volume.
APPLE_DOUBLE_HEADER = b"\x00\x05\x16\x07\x00\x02\x00\x00"
SIDECAR_BYTES = APPLE_DOUBLE_HEADER + b"Mac OS X        \x00\x02"


class SidecarTests(unittest.TestCase):
    """`listed` and `matching` leave out the AppleDouble sidecars macOS writes beside a file or folder on a FAT, exFAT,
    or SMB volume, planted here with the bytes macOS writes, so these hold on every platform; any other `._` entry is
    the caller's."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def plant(self, relative: str, content: bytes = SIDECAR_BYTES) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def names(self, paths: list[Path]) -> list[str]:
        return [path.relative_to(self.root).as_posix() for path in paths]

    def test_a_sidecar_beside_its_file_or_folder_is_neither_listed_nor_matched(self) -> None:
        for name in ("note.md", "docs/inner.md", "deploy-meta/skill.json"):
            self.plant(name, b"text\n")
        for sidecar in ("._note.md", "._docs", "docs/._inner.md", "deploy-meta/._skill.json"):
            self.plant(sidecar)
        self.assertEqual(["deploy-meta", "docs", "note.md"], self.names(file_presence.listed(self.root)))
        self.assertEqual(["note.md"], self.names(matching(self.root, "*.md")))
        self.assertEqual(["deploy-meta", "docs", "note.md"], self.names(matching(self.root, "*")))
        self.assertEqual(["docs/inner.md", "note.md"], self.names(matching(self.root, "**/*.md")))
        self.assertEqual(["deploy-meta/skill.json"], self.names(matching(self.root, "*/*.json")))

    def test_any_other_dot_underscore_entry_is_listed_and_matched(self) -> None:
        for name in ("plain.md", "short.md", "empty.md", "Other.md", "._folder/inside.md"):
            self.plant(name, b"text\n")
        kept = {
            "._alone.md": SIDECAR_BYTES,
            "._plain.md": b"plain text, long enough to hold a header\n",
            "._short.md": APPLE_DOUBLE_HEADER[:7],
            "._empty.md": b"",
            "._": SIDECAR_BYTES,
        }
        for name, content in kept.items():
            self.plant(name, content)
        # A sibling only in another case is no sibling where names keep their case; where they fold it, the listing
        # still gives `Other.md`, never `other.md`, so the sidecar is kept on every platform.
        self.plant("._other.md")
        expected = ["._", "._alone.md", "._empty.md", "._folder", "._other.md", "._plain.md", "._short.md"]
        expected += ["Other.md", "empty.md", "plain.md", "short.md"]
        self.assertEqual(sorted(expected), sorted(self.names(file_presence.listed(self.root))))
        self.assertEqual(
            sorted(name for name in expected if name.endswith(".md")),
            sorted(self.names(matching(self.root, "*.md"))),
        )

    def test_sidecars_are_the_names_listed_leaves_out_so_a_copy_holds_none(self) -> None:
        for name in ("note.md", "plain.md", "docs/inner.md"):
            self.plant(name, b"text\n")
        for sidecar in ("._note.md", "._docs", "docs/._inner.md", "._alone.md"):
            self.plant(sidecar)
        self.plant("._plain.md", b"plain text, long enough to hold a header\n")
        self.assertEqual(
            {"._docs", "._note.md"}, file_presence.sidecars(self.root, [path.name for path in self.root.iterdir()])
        )
        self.assertEqual(set(), file_presence.sidecars(self.root, ["note.md", "._alone.md"]))
        # As shutil.copytree's ignore, folder by folder: the copy holds what listing the original gives.
        target = tempfile.TemporaryDirectory()
        self.addCleanup(target.cleanup)
        copy = Path(target.name) / "copy"
        shutil.copytree(self.root, copy, ignore=file_presence.sidecars)
        self.assertEqual(
            ["._alone.md", "._plain.md", "docs", "docs/inner.md", "note.md", "plain.md"],
            sorted(path.relative_to(copy).as_posix() for path in copy.rglob("*")),
        )

    def test_sidecars_take_a_ds_store_finder_wrote_so_a_copy_holds_none_and_keep_any_other(self) -> None:
        # Finder's header, written out rather than taken from ds_store, so the copy is held to the bytes Finder writes.
        finders = b"\x00\x00\x00\x01Bud1" + b"\x00" * 16
        for name in ("note.md", "docs/inner.md"):
            self.plant(name, b"text\n")
        for store in (".DS_Store", "docs/.DS_Store"):
            self.plant(store, finders)
        self.plant("own/.DS_Store", b"my own notes, long enough to hold a header\n")
        self.assertEqual({".DS_Store"}, file_presence.sidecars(self.root, [path.name for path in self.root.iterdir()]))
        self.assertEqual(set(), file_presence.sidecars(self.root / "own", [".DS_Store"]))
        target = tempfile.TemporaryDirectory()
        self.addCleanup(target.cleanup)
        copy = Path(target.name) / "copy"
        shutil.copytree(self.root, copy, ignore=file_presence.sidecars)
        self.assertEqual(
            ["docs", "docs/inner.md", "note.md", "own", "own/.DS_Store"],
            sorted(path.relative_to(copy).as_posix() for path in copy.rglob("*")),
        )

    def test_a_dot_underscore_entry_whose_header_or_metadata_cannot_be_read_is_listed(self) -> None:
        self.plant("note.md", b"text\n")
        self.plant("._note.md")
        with mock.patch.object(Path, "open", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual(["._note.md", "note.md"], self.names(file_presence.listed(self.root)))
            self.assertEqual(["._note.md", "note.md"], self.names(matching(self.root, "*.md")))
        # An entry whose own metadata cannot be read, as `folder_walk.is_sidecar_entry` raises for one.
        with mock.patch.object(folder_walk, "is_sidecar_entry", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual(["._note.md", "note.md"], self.names(file_presence.listed(self.root)))
            self.assertEqual(["._note.md", "note.md"], self.names(matching(self.root, "*.md")))

    def test_only_a_dot_underscore_name_with_its_sibling_listed_is_opened(self) -> None:
        self.plant("note.md", b"text\n")
        self.plant("._alone.md")
        self.plant("._note.md")
        opened: list[str] = []
        real_open = Path.open

        def watched(path: Path, *args: Any, **kwargs: Any) -> Any:
            opened.append(path.name)
            return real_open(path, *args, **kwargs)

        with mock.patch.object(Path, "open", autospec=True, side_effect=watched):
            self.assertEqual(["._alone.md", "note.md"], self.names(file_presence.listed(self.root)))
        self.assertEqual(["._note.md"], opened)

    def test_a_ds_store_finder_wrote_is_neither_listed_nor_matched_and_any_other_is(self) -> None:
        # Finder's header, written out rather than taken from ds_store, so the listing is held to the bytes Finder
        # writes.
        finders = b"\x00\x00\x00\x01Bud1" + b"\x00" * 16
        for name in ("note.md", "agents/reviewer.agent.md"):
            self.plant(name, b"text\n")
        for store in (".DS_Store", "agents/.DS_Store"):
            self.plant(store, finders)
        self.assertEqual(["agents", "note.md"], self.names(file_presence.listed(self.root)))
        self.assertEqual(["agents", "note.md"], self.names(matching(self.root, "*")))
        self.assertEqual(["agents/reviewer.agent.md"], self.names(matching(self.root, "agents/*")))
        self.assertEqual(["agents/reviewer.agent.md", "note.md"], self.names(matching(self.root, "**/*.md")))
        self.assertEqual([], self.names(matching(self.root, "**/.DS_Store")))
        self.plant("own/.DS_Store", b"my own notes, long enough to hold a header\n")
        self.assertEqual(["own/.DS_Store"], self.names(file_presence.listed(self.root / "own")))
        self.assertEqual(["own/.DS_Store"], self.names(matching(self.root, "**/.DS_Store")))

    def test_a_pattern_in_another_case_matches_no_system_file_where_the_folder_folds_case(self) -> None:
        # `matching` compares a name as its folder's file system does, so where it folds case `.ds_store` and
        # `._note.MD` match the entries `.DS_Store` and `._NOTE.md`; the system's files are left out before any name is
        # compared, so a pattern reaches only the store and the `._` entry `listed` gives, whichever way names compare.
        self.plant("note.md", b"text\n")
        self.plant("._note.md")
        self.plant(".DS_Store", b"\x00\x00\x00\x01Bud1" + b"\x00" * 16)
        self.plant("own/.DS_Store", b"my own notes, long enough to hold a header\n")
        self.plant("own/._NOTE.md")
        for folds, store, sidecar in ((True, ["own/.DS_Store"], ["own/._NOTE.md"]), (False, [], [])):
            with (
                self.subTest(folds=folds),
                mock.patch.dict(path_keys._FOLDS_CASE, clear=True),
                mock.patch.object(path_keys, "_asked_folds_case", return_value=folds),
            ):
                self.assertEqual(["note.md", "own"], self.names(file_presence.listed(self.root)))
                self.assertEqual(store, self.names(matching(self.root, "**/.ds_store")))
                self.assertEqual(sidecar, self.names(matching(self.root, "**/._note.MD")))

    def test_a_ds_store_whose_metadata_cannot_be_read_is_listed_and_matched(self) -> None:
        # Finder's header, written out rather than taken from ds_store, so only the raised metadata read keeps it.
        self.plant("note.md", b"text\n")
        self.plant(".DS_Store", b"\x00\x00\x00\x01Bud1" + b"\x00" * 16)
        # An entry whose own metadata cannot be read, as `folder_walk.is_ds_store_entry` raises for one.
        with mock.patch.object(folder_walk, "is_ds_store_entry", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual([".DS_Store", "note.md"], self.names(file_presence.listed(self.root)))
            self.assertEqual([".DS_Store"], self.names(matching(self.root, "**/.DS_Store")))

    def test_untracked_sidecars_are_the_untracked_names_listed_leaves_out(self) -> None:
        for name in ("note.md", "docs/inner.md", "plain.md"):
            self.plant(name, b"text\n")
        for sidecar in ("._note.md", "._docs", "docs/._inner.md"):
            self.plant(sidecar)
        self.plant("._alone.md")
        self.plant("._plain.md", b"plain text, long enough to hold a header\n")
        untracked = [
            "note.md",
            "._note.md",
            "._docs",
            "docs/._inner.md",
            "._alone.md",
            "._plain.md",
            "._folder/",
            "missing/._gone.md",
        ]
        found = file_presence.untracked_sidecars(self.root, untracked)
        self.assertEqual(frozenset({"._note.md", "._docs", "docs/._inner.md"}), found)
        self.assertEqual(frozenset(), file_presence.untracked_sidecars(self.root, []))

    def test_untracked_sidecars_takes_an_untracked_ds_store_finder_wrote_and_keeps_any_other(self) -> None:
        # Finder's header, written out rather than taken from ds_store, as git_worktrees' and the .NET skills' readings
        # of a checkout's untracked files drop it.
        finders = b"\x00\x00\x00\x01Bud1" + b"\x00" * 16
        self.plant("note.md", b"text\n")
        for store in (".DS_Store", "docs/.DS_Store"):
            self.plant(store, finders)
        self.plant("own/.DS_Store", b"my own notes, long enough to hold a header\n")
        self.plant("folder/.DS_Store/inner.md", b"text\n")
        untracked = [
            "note.md",
            ".DS_Store",
            "docs/.DS_Store",
            "own/.DS_Store",
            "folder/.DS_Store/inner.md",
            "missing/.DS_Store",
        ]
        found = file_presence.untracked_sidecars(self.root, untracked)
        self.assertEqual(frozenset({".DS_Store", "docs/.DS_Store"}), found)

    def test_untracked_sidecars_lists_each_folder_once_and_only_for_a_dot_underscore_name(self) -> None:
        for name in ("a.md", "b.md", "docs/c.md"):
            self.plant(name, b"text\n")
        for sidecar in ("._a.md", "._b.md"):
            self.plant(sidecar)
        listings: list[str] = []
        real_scandir = os.scandir

        def watched(folder: Any) -> Any:
            listings.append(Path(folder).relative_to(self.root).as_posix())
            return real_scandir(folder)

        with mock.patch.object(os, "scandir", side_effect=watched):
            found = file_presence.untracked_sidecars(self.root, ["a.md", "._a.md", "._b.md", "docs/c.md"])
        self.assertEqual(frozenset({"._a.md", "._b.md"}), found)
        self.assertEqual(["."], listings)

    def test_untracked_sidecars_keeps_a_name_whose_folder_cannot_be_listed_or_no_longer_holds_it(self) -> None:
        self.plant("note.md", b"text\n")
        self.plant("._note.md")
        with mock.patch.object(os, "scandir", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual(frozenset(), file_presence.untracked_sidecars(self.root, ["._note.md"]))
        self.assertEqual(frozenset(), file_presence.untracked_sidecars(self.root, ["._gone.md"]))

    def test_a_folder_it_cannot_list_raises_as_iterdir_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            file_presence.listed(self.root / "missing")
        self.plant("file.md", b"text\n")
        with self.assertRaises(NotADirectoryError if sys.platform != "win32" else OSError):
            file_presence.listed(self.root / "file.md")
