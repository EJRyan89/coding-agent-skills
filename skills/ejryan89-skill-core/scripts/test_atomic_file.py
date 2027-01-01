"""Regression tests for the one atomic replace of a file the skills' scripts share."""

from __future__ import annotations

import contextlib
import errno
import io
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
import warnings
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import atomic_file
import file_presence
from atomic_file import (
    NO_HARD_LINK_ERRNOS,
    LinkedFolderError,
    ReadOnlyTargetError,
    UnfinishedCopyError,
    UnfinishedReservationError,
    create_bytes,
    is_read_only,
    present_when_replaced,
    read_refusals,
    refusal_reason_when_replaced,
    refuse_linked_folders,
    refuse_uncreatable,
    refuse_unreplaceable,
    refuse_unwritable,
    replace_bytes,
    replace_text,
    replace_tracked,
    replaced_file,
    while_refused,
)
from file_presence import is_occupied
from flat_text import flat_text
from path_containment import without_extended_prefix
from test_permission_denial import can_deny_access, makes_file_links
from validation_notes import NOTE_MARKER, note_line

DENIABLE = unittest.skipUnless(can_deny_access(), "a mode refuses root nothing on Linux and macOS")
# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "DENIABLE leaves out, for root on Linux and macOS, a test whose permission refuses root nothing "
    "there, so that its outcome never depends on who runs it, as test_permission_denial.can_deny_access reads the "
    "user; and LINKABLE a test that makes a symbolic link where test_permission_denial.makes_file_links finds that "
    "Windows withholds the privilege it needs",
    "attached_volume": "a disk image hdiutil refuses to make or attach, as a loaded macOS runner may, leaves no volume "
    "for the checks to run on; the skip is reported as a note the validation runner prints",
    "AttachedVolumeTests.attach": "it skips nothing: it catches the skip attached_volume raises, to hold its reason",
}


def names_in(folder: str) -> list[str]:
    return sorted(item.name for item in Path(folder).iterdir())


@contextlib.contextmanager
def watched_descriptors() -> Iterator[tuple[list[int], list[int], list[int]]]:
    """The descriptors replace_bytes and create_bytes open, each close of one, and each close that found its
    descriptor already closed. Such a close first gets an unrelated file at that number, as another thread's open
    would, so the close lands where a second close would land."""
    opened: list[int] = []
    closes: list[int] = []
    reused: list[int] = []
    real_mkstemp = tempfile.mkstemp
    real_close = os.close

    def mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
        descriptor, name = real_mkstemp(*args, **kwargs)
        opened.append(descriptor)
        return descriptor, name

    def close(descriptor: int) -> None:
        if descriptor in opened:
            closes.append(descriptor)
            try:
                os.fstat(descriptor)
            except OSError:
                unrelated = os.open(os.devnull, os.O_RDONLY)
                os.dup2(unrelated, descriptor)
                real_close(unrelated)
                reused.append(descriptor)
        real_close(descriptor)

    with (
        mock.patch.object(tempfile, "mkstemp", mkstemp),
        mock.patch.object(os, "close", close),
    ):
        yield opened, closes, reused


class ProbeTests(unittest.TestCase):
    """refuse_uncreatable: whether the folder a replace would write its copy in takes a new file, leaving nothing."""

    def test_a_writable_folder_passes_and_keeps_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            path.write_bytes(b"{}")
            refuse_uncreatable(path)
            self.assertEqual(["state.json"], names_in(temporary))
            self.assertEqual(b"{}", path.read_bytes())

    @unittest.skipIf(sys.platform == "win32", "Windows gives a folder no permission that refuses a new file in it")
    @DENIABLE
    def test_a_read_only_folder_is_refused_naming_the_file_and_keeps_nothing(self) -> None:
        # Linux and macOS: the folder's permission, not the file's, refuses the copy a replace writes beside the file.
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "store"
            folder.mkdir()
            path = folder / "state.json"
            path.write_bytes(b"{}")
            folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
            try:
                with self.assertRaises(PermissionError) as caught:
                    refuse_uncreatable(path)
            finally:
                folder.chmod(stat.S_IRWXU)
            self.assertEqual(str(path), caught.exception.filename)
            self.assertIn("its folder takes no new file, so it cannot be replaced", str(caught.exception))
            self.assertEqual(["state.json"], names_in(str(folder)))

    def test_a_file_in_the_folder_s_place_is_refused_and_nothing_is_made(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            blocker = Path(temporary) / "store"
            blocker.write_bytes(b"not a folder")
            path = blocker / "state.json"
            with self.assertRaises(OSError) as caught:
                refuse_uncreatable(path)
            self.assertEqual(str(path), caught.exception.filename)
            self.assertEqual(["store"], names_in(temporary))
            self.assertEqual(b"not a folder", blocker.read_bytes())

    def test_a_missing_folder_is_left_to_the_replace_that_makes_it_and_none_is_made(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "inner" / "deeper" / "state.json"
            refuse_uncreatable(path)
            self.assertEqual([], names_in(temporary))

    def test_a_probe_file_that_cannot_be_removed_is_named(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            unlink = Path.unlink
            with (
                mock.patch.object(Path, "unlink", side_effect=OSError(errno.EBUSY, "busy")),
                self.assertRaises(UnfinishedCopyError) as caught,
            ):
                refuse_uncreatable(path)
            left = caught.exception.copy
            self.assertEqual(path, caught.exception.target)
            self.assertRegex(left.name, r"^\.state\.json\..+\.tmp$")
            self.assertEqual([left.name], names_in(temporary))
            unlink(left)


class UnwritableTests(unittest.TestCase):
    """refuse_unwritable: what a write of a file would meet, asked before the work that leads to it."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_a_file_that_can_be_written_or_made_passes_and_nothing_is_left(self) -> None:
        kept = self.root / "kept.json"
        kept.write_bytes(b"{}")
        for path in (kept, self.root / "new.json", self.root / "new" / "deeper" / "new.json"):
            with self.subTest(path=path.name):
                refuse_unwritable(path)
        self.assertEqual((["kept.json"], b"{}"), (names_in(str(self.root)), kept.read_bytes()))

    def test_a_read_only_file_and_a_folder_in_its_place_are_refused_naming_it(self) -> None:
        locked = self.root / "locked.json"
        locked.write_bytes(b"{}")
        locked.chmod(stat.S_IRUSR)
        self.addCleanup(locked.chmod, stat.S_IRUSR | stat.S_IWUSR)
        folder = self.root / "folder.json"
        folder.mkdir()
        for path, refusal in ((locked, ReadOnlyTargetError), (folder, IsADirectoryError)):
            with self.subTest(path=path.name):
                with self.assertRaises(refusal) as raised:
                    refuse_unwritable(path)
                self.assertEqual(str(path), raised.exception.filename)
        self.assertEqual(["folder.json", "locked.json"], names_in(str(self.root)))

    def test_a_path_with_no_folder_above_it_there_as_on_a_missing_drive_passes_and_makes_nothing(self) -> None:
        for path in (self.root / "new" / "new.json", Path(self.root.anchor), Path("new.json")):
            with (
                self.subTest(path=str(path)),
                mock.patch.object(atomic_file, "is_occupied", return_value=False),
                mock.patch.object(atomic_file, "own_entry", return_value=None),
                mock.patch.object(tempfile, "mkstemp", side_effect=AssertionError("a file was made")),
            ):
                refuse_unwritable(path)
        self.assertEqual([], names_in(str(self.root)))

    def test_a_file_where_a_folder_above_belongs_is_refused_however_far_up_it_is(self) -> None:
        blocker = self.root / "store"
        blocker.write_bytes(b"not a folder")
        for path in (blocker / "new.json", blocker / "inner" / "deeper" / "new.json"):
            with self.subTest(path=path.name), self.assertRaises(OSError) as raised:
                refuse_unwritable(path)
            self.assertIn(str(blocker), str(raised.exception.filename))
        self.assertEqual((["store"], b"not a folder"), (names_in(str(self.root)), blocker.read_bytes()))

    @unittest.skipIf(sys.platform == "win32", "Windows gives a folder no permission that refuses a new file in it")
    @DENIABLE
    def test_a_folder_that_takes_no_new_file_refuses_a_file_in_it_and_one_whose_own_folder_is_still_to_be_made(
        self,
    ) -> None:
        store = self.root / "store"
        store.mkdir()
        (store / "kept.json").write_bytes(b"{}")
        store.chmod(stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(store.chmod, stat.S_IRWXU)
        for path in (store / "kept.json", store / "new" / "deeper" / "new.json"):
            with (
                self.subTest(path=path.name),
                self.assertRaisesRegex(PermissionError, "its folder takes no new file"),
            ):
                refuse_unwritable(path)
        self.assertEqual(["kept.json"], names_in(str(store)))

    @LINKABLE
    def test_a_link_to_a_read_only_file_is_refused_and_one_to_nothing_passes_as_a_replace_takes_its_place(self) -> None:
        kept = self.root / "kept.json"
        kept.write_bytes(b"{}")
        kept.chmod(stat.S_IRUSR)
        link = self.root / "state.json"
        link.symlink_to(kept)
        try:
            for ask in (refuse_unwritable, lambda path: replace_bytes(path, b"[]")):
                with self.assertRaises(ReadOnlyTargetError):
                    ask(link)
        finally:
            kept.chmod(stat.S_IRUSR | stat.S_IWUSR)
        kept.unlink()
        refuse_unwritable(link)
        self.assertTrue(link.is_symlink())


def link_folder(target: Path, link: Path) -> None:
    """A real link to a folder: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


class ReplaceTrackedTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "checkout"
        self.outside = Path(temporary.name) / "outside"
        self.root.mkdir()
        self.outside.mkdir()

    def test_a_tracked_file_is_written_with_the_tracked_mode_making_its_folders(self) -> None:
        replace_tracked(self.root, Path("docs/new/notes.md"), "notes\n")
        written = self.root / "docs" / "new" / "notes.md"
        self.assertEqual(b"notes\n", written.read_bytes())
        if sys.platform != "win32":
            self.assertEqual(0o644, stat.S_IMODE(written.stat().st_mode))
        replace_tracked(self.root, Path("record.bin"), b"\x00\x01")
        self.assertEqual(b"\x00\x01", (self.root / "record.bin").read_bytes())

    def test_a_check_is_run_with_the_copy_ready_and_what_it_raises_leaves_the_file_as_it_is(self) -> None:
        class Changed(Exception):
            pass

        def check() -> None:
            staged.append(len(names_in(str(self.root))))
            if notes.read_text(encoding="utf-8") != "read\n":
                raise Changed

        notes, staged = self.root / "notes.md", list[int]()
        notes.write_text("read\n", encoding="utf-8")
        replace_tracked(self.root, Path("notes.md"), "next\n", check=check)
        self.assertEqual("next\n", notes.read_text(encoding="utf-8"))
        with self.assertRaises(Changed):
            replace_tracked(self.root, Path("notes.md"), "lost\n", check=check)
        self.assertEqual("next\n", notes.read_text(encoding="utf-8"))
        self.assertEqual(([2, 2], ["notes.md"]), (staged, names_in(str(self.root))))

    @LINKABLE
    def test_a_link_at_the_file_s_path_is_replaced_and_never_written_through(self) -> None:
        kept = self.outside / "kept.md"
        kept.write_text("outside\n", encoding="utf-8")
        (self.root / "notes.md").symlink_to(kept)
        (self.root / "dangling.md").symlink_to(self.outside / "created.md")
        replace_tracked(self.root, Path("notes.md"), "inside\n")
        replace_tracked(self.root, Path("dangling.md"), "inside\n")
        self.assertEqual("outside\n", kept.read_text(encoding="utf-8"))
        self.assertFalse((self.outside / "created.md").exists())
        for name in ("notes.md", "dangling.md"):
            self.assertFalse((self.root / name).is_symlink())
            self.assertEqual("inside\n", (self.root / name).read_text(encoding="utf-8"))

    def test_a_link_at_a_folder_on_the_way_is_refused_before_anything_is_written(self) -> None:
        (self.root / "docs").mkdir()
        link_folder(self.outside, self.root / "docs" / "linked")
        for relative in ("docs/linked/notes.md", "docs/linked/deeper/notes.md"):
            with self.subTest(relative=relative):
                with self.assertRaisesRegex(LinkedFolderError, "linked is a link, which a write of a tracked file"):
                    replace_tracked(self.root, Path(relative), "inside\n")
                self.assertEqual([], list(self.outside.iterdir()))

    def test_a_tracked_file_that_can_be_replaced_or_made_passes_and_nothing_is_left(self) -> None:
        (self.root / "notes.md").write_text("kept\n", encoding="utf-8")
        for relative in ("notes.md", "new.md", "docs/new/deeper/notes.md"):
            with self.subTest(relative=relative):
                refuse_unreplaceable(self.root, Path(relative))
        self.assertEqual(["notes.md"], names_in(str(self.root)))
        self.assertEqual("kept\n", (self.root / "notes.md").read_text(encoding="utf-8"))

    def test_a_read_only_file_a_folder_in_its_place_and_a_linked_folder_are_refused_before_a_replace(self) -> None:
        locked = self.root / "locked.md"
        locked.write_text("kept\n", encoding="utf-8")
        locked.chmod(stat.S_IRUSR)
        self.addCleanup(locked.chmod, stat.S_IRUSR | stat.S_IWUSR)
        (self.root / "folder.md").mkdir()
        link_folder(self.outside, self.root / "linked")
        for relative, refusal, named in (
            ("locked.md", ReadOnlyTargetError, "locked.md"),
            ("folder.md", IsADirectoryError, "folder.md"),
            ("linked/notes.md", LinkedFolderError, "linked"),
        ):
            with self.subTest(relative=relative), self.assertRaisesRegex(refusal, re.escape(named)):
                refuse_unreplaceable(self.root, Path(relative))
        self.assertEqual(["folder.md", "linked", "locked.md"], names_in(str(self.root)))
        self.assertEqual([], list(self.outside.iterdir()))

    @unittest.skipIf(sys.platform == "win32", "Windows gives a folder no permission that refuses a new file in it")
    @DENIABLE
    def test_a_folder_that_takes_no_new_file_refuses_a_file_in_it_and_one_whose_own_folder_is_still_to_be_made(
        self,
    ) -> None:
        store = self.root / "store"
        store.mkdir()
        (store / "notes.md").write_text("kept\n", encoding="utf-8")
        store.chmod(stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(store.chmod, stat.S_IRWXU)
        for relative in ("store/notes.md", "store/new/deeper/notes.md"):
            with (
                self.subTest(relative=relative),
                self.assertRaisesRegex(PermissionError, "its folder takes no new file"),
            ):
                refuse_unreplaceable(self.root, Path(relative))
        self.assertEqual(["notes.md"], names_in(str(store)))

    @LINKABLE
    def test_a_link_at_the_file_s_path_passes_since_the_replace_takes_its_place(self) -> None:
        (self.root / "dangling.md").symlink_to(self.outside / "created.md")
        refuse_unreplaceable(self.root, Path("dangling.md"))
        replace_tracked(self.root, Path("dangling.md"), "inside\n")
        self.assertEqual("inside\n", (self.root / "dangling.md").read_text(encoding="utf-8"))
        self.assertEqual([], list(self.outside.iterdir()))

    @LINKABLE
    def test_a_link_to_a_read_only_file_is_replaced_and_the_file_kept_as_it_was(self) -> None:
        kept = self.outside / "kept.md"
        kept.write_text("outside\n", encoding="utf-8")
        kept.chmod(stat.S_IRUSR)
        self.addCleanup(kept.chmod, stat.S_IRUSR | stat.S_IWUSR)
        link = self.root / "notes.md"
        link.symlink_to(kept)
        refuse_unreplaceable(self.root, Path("notes.md"))
        self.assertTrue(link.is_symlink())
        replace_tracked(self.root, Path("notes.md"), "inside\n")
        self.assertEqual((False, "inside\n"), (link.is_symlink(), link.read_text(encoding="utf-8")))
        self.assertEqual("outside\n", kept.read_text(encoding="utf-8"))
        self.assertFalse(kept.stat().st_mode & stat.S_IWUSR, "the file the link led to keeps its mode")

    def test_a_read_only_tracked_file_is_refused_by_the_replace_and_kept(self) -> None:
        locked = self.root / "locked.md"
        locked.write_text("kept\n", encoding="utf-8")
        locked.chmod(stat.S_IRUSR)
        self.addCleanup(locked.chmod, stat.S_IRUSR | stat.S_IWUSR)
        with self.assertRaises(ReadOnlyTargetError) as raised:
            replace_tracked(self.root, Path("locked.md"), "new\n")
        self.assertEqual(locked, raised.exception.target)
        self.assertEqual((["locked.md"], "kept\n"), (names_in(str(self.root)), locked.read_text(encoding="utf-8")))

    @LINKABLE
    def test_a_link_to_a_folder_is_refused_only_where_the_replace_would_refuse_it(self) -> None:
        link = self.root / "to-folder.md"
        link.symlink_to(self.outside, target_is_directory=True)
        if sys.platform == "win32":
            with self.assertRaises(IsADirectoryError) as raised:
                refuse_unreplaceable(self.root, Path("to-folder.md"))
            self.assertEqual(("a link to a folder is in the file's place", str(link)), self.reason(raised.exception))
            with self.assertRaises(PermissionError):
                replace_tracked(self.root, Path("to-folder.md"), "inside\n")
            self.assertTrue(link.is_symlink())
        else:
            refuse_unreplaceable(self.root, Path("to-folder.md"))
            replace_tracked(self.root, Path("to-folder.md"), "inside\n")
            self.assertEqual("inside\n", link.read_text(encoding="utf-8"))
        self.assertEqual([], list(self.outside.iterdir()))

    @LINKABLE
    def test_a_link_the_system_keeps_as_a_folder_is_refused_naming_it(self) -> None:
        # Windows marks a link made to a folder as one; its metadata stands in on every platform.
        link = self.root / "to-folder.md"
        link.symlink_to(self.outside, target_is_directory=True)
        marked = stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT
        entry = types.SimpleNamespace(st_mode=link.lstat().st_mode, st_file_attributes=marked)
        with (
            mock.patch.object(atomic_file, "own_entry", return_value=entry),
            self.assertRaises(IsADirectoryError) as raised,
        ):
            refuse_unreplaceable(self.root, Path("to-folder.md"))
        self.assertEqual(("a link to a folder is in the file's place", str(link)), self.reason(raised.exception))

    def test_a_folder_in_the_file_s_place_is_refused_naming_it(self) -> None:
        (self.root / "notes.md").mkdir()
        with self.assertRaises(IsADirectoryError) as raised:
            refuse_unreplaceable(self.root, Path("notes.md"))
        expected = ("a folder is in the file's place", str(self.root / "notes.md"))
        self.assertEqual(expected, self.reason(raised.exception))

    def reason(self, error: OSError) -> tuple[str | None, str]:
        """What `error` says went wrong, and the path it names."""
        return error.strerror, str(error.filename)

    def test_the_root_itself_is_the_caller_s_choice_and_a_missing_folder_ends_the_walk(self) -> None:
        linked_root = self.outside.parent / "linked-root"
        link_folder(self.root, linked_root)
        refuse_linked_folders(linked_root, Path("absent/deeper/notes.md"))
        replace_tracked(linked_root, Path("notes.md"), "inside\n")
        self.assertEqual("inside\n", (self.root / "notes.md").read_text(encoding="utf-8"))

    def test_a_path_that_names_no_place_below_the_root_raises_value_error(self) -> None:
        for relative in ("", "../outside/notes.md", "docs/../../notes.md", str(self.outside / "notes.md")):
            with self.subTest(relative=relative), self.assertRaises(ValueError):
                replace_tracked(self.root, Path(relative), "inside\n")
        self.assertEqual([], list(self.outside.iterdir()))

    def test_a_folder_whose_metadata_cannot_be_read_raises_its_oserror(self) -> None:
        (self.root / "docs").mkdir()
        refused = PermissionError(errno.EACCES, "Permission denied")
        with (
            mock.patch.object(atomic_file, "is_link_or_junction", side_effect=refused),
            self.assertRaises(PermissionError) as raised,
        ):
            refuse_linked_folders(self.root, Path("docs/notes.md"))
        self.assertIs(refused, raised.exception)


class ReplacedFileTests(unittest.TestCase):
    """replaced_file: the file a replacement of a path the user named writes, so a link there stays a link."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.path = self.root / "named.csv"

    def test_a_file_and_a_path_where_nothing_is_are_their_own_and_take_the_writers_mode(self) -> None:
        self.assertEqual((self.path, 0o600), replaced_file(self.path))
        self.path.write_bytes(b"old")
        self.path.chmod(0o640)
        self.assertEqual((self.path, 0o600), replaced_file(self.path))
        self.assertEqual(
            (self.root / "no folder" / "x", 0o644), replaced_file(self.root / "no folder" / "x", mode=0o644)
        )

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_a_link_gives_the_file_its_last_link_leads_to_and_the_mode_it_has(self) -> None:
        kept = self.root / "synced" / "kept.csv"
        kept.parent.mkdir()
        kept.write_bytes(b"old")
        kept.chmod(0o640)
        (self.root / "between.csv").symlink_to(Path("synced") / "kept.csv")
        self.path.symlink_to("between.csv")
        self.assertEqual((kept, 0o640), replaced_file(self.path))
        self.assertEqual((kept, 0o640), replaced_file(self.path, mode=0o644))
        self.assertTrue(self.path.is_symlink())
        self.assertTrue((self.root / "between.csv").is_symlink())

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_a_link_to_nothing_is_refused_naming_the_link_with_the_link_kept_and_nothing_made(self) -> None:
        # Whether the folder it leads into is there or not: replacing the link would leave a file on a disk that is not
        # mounted with nothing leading to it, and writing through it would create a file outside the writer's folder.
        for target in (self.root / "missing.csv", self.root / "away" / "missing.csv"):
            with self.subTest(target=target.name):
                self.path.symlink_to(target)
                with self.assertRaises(file_presence.LinkToNothing) as refused:
                    replaced_file(self.path)
                self.assertEqual(
                    f"[Errno {errno.ENOENT}] a link to a file that is not there; bring the file back, or remove the "
                    f"link: {str(self.path)!r}",
                    str(refused.exception),
                )
                self.assertNotIsInstance(refused.exception, file_presence.ABSENT)
                self.assertEqual([self.path], list(self.root.iterdir()))
                self.path.unlink()

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_a_link_to_anything_but_a_file_and_a_loop_are_refused(self) -> None:
        (self.root / "folder").mkdir()
        self.path.symlink_to(self.root / "folder", target_is_directory=True)
        with self.assertRaises(file_presence.NotAFile):
            replaced_file(self.path)
        loop = self.root / "loop"
        loop.symlink_to(loop)
        with self.assertRaises(OSError) as refused:
            replaced_file(loop)
        self.assertEqual(errno.ELOOP, refused.exception.errno)


class ReplaceTests(unittest.TestCase):
    def test_each_failure_closes_the_descriptor_once_leaves_the_target_and_removes_the_copy(self) -> None:
        for name, failure in (
            ("chmod", mock.patch.object(Path, "chmod", side_effect=OSError("synthetic chmod"))),
            ("write", mock.patch.object(os, "write", side_effect=OSError("synthetic write"))),
            ("fsync", mock.patch.object(os, "fsync", side_effect=OSError("synthetic fsync"))),
            ("replace", mock.patch.object(Path, "replace", side_effect=OSError("synthetic replace"))),
        ):
            with self.subTest(failure=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "state.json"
                path.write_bytes(b"previous\n")
                with (
                    watched_descriptors() as (opened, closes, reused),
                    failure,
                    self.assertRaisesRegex(OSError, f"^synthetic {name}$") as raised,
                ):
                    replace_text(path, "next\n")
                self.assertIs(OSError, type(raised.exception), "the failure is raised as it was")
                self.assertEqual(1, len(opened))
                self.assertEqual(opened, closes)
                self.assertEqual([], reused)
                with self.assertRaises(OSError):
                    os.fstat(opened[0])
                self.assertEqual(b"previous\n", path.read_bytes())
                self.assertEqual(["state.json"], names_in(temporary))

    def test_a_failure_that_is_not_an_oserror_removes_the_copy_too(self) -> None:
        for name, failure, raised in (
            (
                "interrupted write",
                mock.patch.object(os, "write", side_effect=KeyboardInterrupt),
                KeyboardInterrupt,
            ),
            (
                "interrupted replace",
                mock.patch.object(Path, "replace", side_effect=KeyboardInterrupt),
                KeyboardInterrupt,
            ),
            ("defect", mock.patch.object(os, "fsync", side_effect=ValueError("synthetic")), ValueError),
        ):
            with self.subTest(failure=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "state.json"
                path.write_bytes(b"previous\n")
                with watched_descriptors() as (opened, closes, _reused), failure, self.assertRaises(raised):
                    replace_text(path, "next\n")
                self.assertEqual(opened, closes)
                self.assertEqual(b"previous\n", path.read_bytes())
                self.assertEqual(["state.json"], names_in(temporary), "no copy is left beside the target")

    def test_success_closes_the_descriptor_once_and_writes_every_byte(self) -> None:
        real_write = os.write

        def short_write(descriptor: int, data: Any) -> int:
            return real_write(descriptor, bytes(data[:1]))

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            path.write_bytes(b"previous\n")
            with (
                watched_descriptors() as (opened, closes, reused),
                mock.patch.object(os, "write", short_write),
            ):
                replace_text(path, "café\nnext\n")
            self.assertEqual(1, len(opened))
            self.assertEqual(opened, closes)
            self.assertEqual([], reused)
            self.assertEqual("café\nnext\n".encode(), path.read_bytes())
            self.assertEqual(["state.json"], names_in(temporary))

    def test_bytes_that_are_not_utf8_replace_the_file_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "condition.txt"
            path.write_bytes(b"previous\n")
            with watched_descriptors() as (opened, closes, _reused):
                replace_bytes(path, b"caf\xc3\xa9 \xff\xc3")
            self.assertEqual(opened, closes)
            self.assertEqual(b"caf\xc3\xa9 \xff\xc3", path.read_bytes())
            self.assertEqual(["condition.txt"], names_in(temporary))

    def test_a_missing_folder_is_made(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "inner" / "deeper" / "state.json"
            replace_text(path, "next\n")
            self.assertEqual(b"next\n", path.read_bytes())

    def test_a_folder_that_cannot_be_made_or_text_utf8_cannot_encode_fails_before_a_copy_exists(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            blocker = Path(temporary) / "blocker"
            blocker.write_bytes(b"a file where the folder would go\n")
            path = Path(temporary) / "state.json"
            path.write_bytes(b"previous\n")
            for name, target, content, error in (
                ("mkdir", blocker / "inner" / "state.json", "next\n", OSError),
                ("lone surrogate", path, "next \ud800\n", UnicodeEncodeError),
            ):
                with (
                    self.subTest(failure=name),
                    watched_descriptors() as (opened, _closes, _reused),
                    self.assertRaises(error),
                ):
                    replace_text(target, content)
                self.assertEqual([], opened, "no copy was made")
            self.assertEqual(b"previous\n", path.read_bytes())
            self.assertEqual(["blocker", "state.json"], names_in(temporary))

    def test_the_replacement_has_the_mode_it_is_asked_for(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            for mode in (0o600, 0o644):
                with self.subTest(mode=oct(mode)):
                    path = Path(temporary) / f"state-{mode:o}.json"
                    replace_text(path, "next\n", mode=mode)
                    self.assertEqual(b"next\n", path.read_bytes())
                    if os.name != "nt":  # Windows keeps no permission bits but read-only
                        self.assertEqual(mode, path.stat().st_mode & 0o777)

    def test_a_copy_that_cannot_be_removed_is_named_in_an_oserror(self) -> None:
        for name, failure in (
            ("refused replace", OSError("synthetic replace")),
            ("interrupted replace", KeyboardInterrupt()),
        ):
            with self.subTest(failure=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "state.json"
                path.write_bytes(b"previous\n")
                with (
                    mock.patch.object(Path, "replace", side_effect=failure),
                    mock.patch.object(Path, "unlink", side_effect=OSError("synthetic unlink")),
                    self.assertRaises(UnfinishedCopyError) as raised,
                ):
                    replace_text(path, "next\n")
                copies = [item for item in Path(temporary).iterdir() if item.name != "state.json"]
                self.assertEqual(1, len(copies), "the copy stays where the error says")
                error = raised.exception
                self.assertIsInstance(error, OSError)
                self.assertEqual(
                    f"Cannot remove {copies[0]}, the unfinished copy of {path}: synthetic unlink", str(error)
                )
                self.assertEqual((path, copies[0]), (error.target, error.copy))
                self.assertIs(failure, error.failure)
                self.assertIs(error.removal, error.__cause__)
                self.assertRegex(str(error.removal), re.escape("synthetic unlink"))
                self.assertIs(failure, error.removal.__context__)
                self.assertEqual(b"previous\n", path.read_bytes())


# A reader in a process of its own, as a reviewer guard reads a run's run.json: it opens the file its first argument
# names through Python's open, which never shares delete access on Windows, says so, and holds it until a line arrives.
READER = "import sys\nwith open(sys.argv[1], 'rb') as held:\n    print('held', flush=True)\n    sys.stdin.readline()\n"


@contextlib.contextmanager
def held_open(path: Path) -> Iterator[Callable[[], None]]:
    """Hold `path` open in another process through Python's open, and yield what lets go of it, which returns once
    that process has ended. Leaving the block lets go too."""
    reader = subprocess.Popen(
        [sys.executable, "-c", READER, str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    )
    assert reader.stdin is not None
    assert reader.stdout is not None
    stdin, stdout = reader.stdin, reader.stdout

    def let_go() -> None:
        if reader.poll() is None:
            with contextlib.suppress(OSError):
                stdin.write("\n")
                stdin.flush()
            reader.wait(timeout=30)

    try:
        if stdout.readline() != "held\n":
            raise AssertionError("the reader did not open the file")
        yield let_go
    finally:
        let_go()
        stdin.close()
        stdout.close()


class ReplaceRefusedForAMomentTests(unittest.TestCase):
    """A replace whose target another process holds open for a moment, as Windows refuses one while a handle holds the
    target without delete sharing."""

    def replace(
        self, refusals: int | None, failure: BaseException | None = None, interrupt: BaseException | None = None
    ) -> tuple[BaseException | None, list[float], int, str]:
        """replace_text over a target whose replace is refused with PermissionError `refusals` times, or every time
        for None, then fails with `failure` if given, with each wait raising `interrupt` if given. Returns what it
        raised, the waits, the tries, and the target's text, after holding that no copy is left."""
        real_replace = Path.replace
        tries: list[Path] = []
        waits: list[float] = []

        def replace(self: Path, target: Any) -> Path:
            tries.append(self)
            if refusals is None or len(tries) <= refusals:
                raise PermissionError(errno.EACCES, "the file is being used by another process", str(target))
            if failure is not None:
                raise failure
            return real_replace(self, target)

        def wait(seconds: float) -> None:
            waits.append(seconds)
            if interrupt is not None:
                raise interrupt

        raised: BaseException | None = None
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "run.json"
            path.write_text("previous\n", encoding="utf-8")
            with mock.patch.object(Path, "replace", replace), mock.patch.object(time, "sleep", wait):
                try:
                    replace_text(path, "next\n")
                except (OSError, KeyboardInterrupt) as error:
                    raised = error
            self.assertEqual(["run.json"], names_in(temporary), "no copy is left")
            self.assertEqual(1, len(set(tries)), "every try replaces with the one copy")
            return raised, waits, len(tries), path.read_text(encoding="utf-8")

    def test_a_replace_refused_for_a_while_is_made_after_short_waits(self) -> None:
        # Holds on every platform, by injected refusals.
        self.assertEqual((None, [0.01, 0.02, 0.04], 4, "next\n"), self.replace(3))
        self.assertEqual((None, [], 1, "next\n"), self.replace(0), "a replace not refused never waits")

    def test_a_replace_refused_throughout_raises_the_last_refusal_after_a_bounded_back_off(self) -> None:
        # Holds on every platform. The back-off is pinned against literals: five waits of 10, 20, 40, 80, and 160 ms,
        # 0.31 s in all, and a try after each.
        raised, waits, tries, text = self.replace(None)
        self.assertIs(PermissionError, type(raised), "the refusal is raised as it was")
        self.assertEqual("the file is being used by another process", getattr(raised, "strerror", None))
        self.assertEqual(([0.01, 0.02, 0.04, 0.08, 0.16], 6, "previous\n"), (waits, tries, text))
        self.assertAlmostEqual(0.31, sum(waits), msg="about a third of a second in all")

    def test_any_other_failure_is_raised_as_it_was_and_never_tried_again(self) -> None:
        # Holds on every platform: only a PermissionError, the refusal a reader holding the target explains, is tried
        # again, so no other failure is retried or masked, whether it comes first or after refusals.
        for failure in (
            OSError(errno.EXDEV, "Invalid cross-device link"),
            FileNotFoundError(errno.ENOENT, "No such file or directory"),
            IsADirectoryError(errno.EISDIR, "Is a directory"),
            OSError("synthetic replace"),
        ):
            with self.subTest(failure=repr(failure)):
                self.assertEqual((failure, [], 1, "previous\n"), self.replace(0, failure))
                self.assertEqual((failure, [0.01, 0.02], 3, "previous\n"), self.replace(2, failure))

    def test_an_interrupt_in_a_wait_removes_the_copy_and_is_raised(self) -> None:
        interrupt = KeyboardInterrupt()
        self.assertEqual((interrupt, [0.01], 1, "previous\n"), self.replace(None, interrupt=interrupt))

    def test_a_check_runs_before_every_try_so_a_save_made_during_a_wait_is_kept(self) -> None:
        # Holds on every platform, by injected refusals. The refusal is what a session saving the target causes, so the
        # target it is tried over again may be another than the one the caller compared.
        class Changed(Exception):
            pass

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "run.json"
            path.write_text("previous\n", encoding="utf-8")
            staged: list[int] = []

            def check() -> None:
                staged.append(len(names_in(temporary)))
                if path.read_text(encoding="utf-8") != "previous\n":
                    raise Changed

            def wait(_seconds: float) -> None:
                path.write_text("saved\n", encoding="utf-8")

            refusing = mock.Mock(side_effect=PermissionError(errno.EACCES, "the file is being used"))
            with (
                mock.patch.object(Path, "replace", refusing),
                mock.patch.object(time, "sleep", wait),
                self.assertRaises(Changed),
            ):
                replace_text(path, "next\n", check=check)
            self.assertEqual(1, refusing.call_count, "no try follows a check that raised")
            self.assertEqual([2, 2], staged, "each check runs with the copy already beside the target")
            self.assertEqual("saved\n", path.read_text(encoding="utf-8"))
            self.assertEqual(["run.json"], names_in(temporary), "no copy is left")

    def test_a_check_that_passes_is_asked_once_before_each_try_and_lets_the_replace_through(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "run.json"
            path.write_bytes(b"previous\n")
            real_replace, order = Path.replace, list[str]()

            def replace(copy: Path, target: Any) -> Path:
                order.append("replace")
                if order.count("replace") < 3:
                    raise PermissionError(errno.EACCES, "the file is being used")
                return real_replace(copy, target)

            with mock.patch.object(Path, "replace", replace), mock.patch.object(time, "sleep"):
                replace_bytes(path, b"next\n", check=lambda: order.append("check"))
            self.assertEqual(["check", "replace"] * 3, order)
            self.assertEqual(b"next\n", path.read_bytes())

    def test_an_interrupt_once_the_replace_is_made_leaves_the_new_file_and_no_copy(self) -> None:
        real_replace = Path.replace

        def made_then_interrupted(copy: Path, target: Any) -> None:
            real_replace(copy, target)
            raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "run.json"
            path.write_bytes(b"previous\n")
            with mock.patch.object(Path, "replace", made_then_interrupted), self.assertRaises(KeyboardInterrupt):
                replace_bytes(path, b"next\n")
            self.assertEqual((b"next\n", ["run.json"]), (path.read_bytes(), names_in(temporary)))

    def test_a_reader_holding_the_target_open_for_a_moment_keeps_no_replace_from_finishing(self) -> None:
        # A real reader in another process holds the target open through Python's open and lets go at the replace's
        # first wait. Holds on every platform, and says how each answers: Linux and macOS replace a file another
        # process holds open, so the replace never waits; Windows refuses it, as CI's Windows runner showed with
        # PermissionError and WinError 5, while the reader's handle lacks delete sharing, so the replace waits once
        # and is made when the reader has let go.
        real_sleep = time.sleep
        waits: list[float] = []
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "run.json"
            path.write_text("previous\n", encoding="utf-8")
            with held_open(path) as let_go:

                def let_go_then_wait(seconds: float) -> None:
                    waits.append(seconds)
                    let_go()
                    real_sleep(seconds)

                with mock.patch.object(time, "sleep", let_go_then_wait):
                    replace_text(path, "next\n")
            self.assertEqual("next\n", path.read_text(encoding="utf-8"))
            self.assertEqual(["run.json"], names_in(temporary))
            self.assertEqual([0.01] if sys.platform == "win32" else [], waits)


class WhileRefusedTests(unittest.TestCase):
    """while_refused, the one table of waits, tries again each refusal it is given and nothing else."""

    def run_refused(self, failures: Sequence[BaseException], refusal: Any) -> tuple[Any, list[float]]:
        """What while_refused gives or raises for an action that raises each of `failures` in turn, then returns 1."""
        waits: list[float] = []
        remaining = list(failures)

        def action() -> int:
            if remaining:
                raise remaining.pop(0)
            return 1

        with mock.patch.object(time, "sleep", waits.append):
            try:
                value: Any = while_refused(action, refusal)
            except OSError as error:
                value = error
        return value, waits

    def test_each_refusal_of_a_tuple_is_tried_again_after_the_same_waits(self) -> None:
        refused = [PermissionError(errno.EACCES, "denied"), FileNotFoundError(errno.ENOENT, "absent")]
        self.assertEqual((1, [0.01, 0.02]), self.run_refused(refused, (PermissionError, FileNotFoundError)))

    def test_an_error_not_among_the_refusals_is_raised_at_once(self) -> None:
        absent = FileNotFoundError(errno.ENOENT, "absent")
        self.assertEqual((absent, []), self.run_refused([absent], PermissionError))
        self.assertEqual((absent, [0.01]), self.run_refused([PermissionError(), absent], (PermissionError,)))


@contextlib.contextmanager
def hidden_for_a_moment(path: Path, tries: int | None, *, passing: int = 0) -> Iterator[list[float]]:
    """Every stat and read of `path`, by any spelling that resolves to it, fails with FileNotFoundError, as one may on
    Windows while another process replaces the file through atomic_file, until `tries` waits have passed, or
    throughout for None; the first `passing` of them pass, as a check made before the replace began does. It is
    Windows' behavior on every platform, so atomic_file waits it out as it does on Windows. atomic_file's own sleep
    records each of its waits in the list it yields instead of sleeping; every other sleep, such as a subprocess's
    wait for its child, is left as it is, so neither spins nor counts. The other suites import it for the readers of
    files another process replaces."""
    waits: list[float] = []
    calls: list[Path] = []
    target = os.path.realpath(path)
    real_stat, real_read_text, real_read_bytes = Path.stat, Path.read_text, Path.read_bytes

    def refuse(self: Path) -> None:
        if os.path.realpath(self) != target:
            return
        calls.append(self)
        if len(calls) > passing and (tries is None or len(waits) < tries):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(self))

    def stat(self: Path, *args: Any, **kwargs: Any) -> os.stat_result:
        refuse(self)
        return real_stat(self, *args, **kwargs)

    def read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        refuse(self)
        return real_read_text(self, *args, **kwargs)

    def read_bytes(self: Path) -> bytes:
        refuse(self)
        return real_read_bytes(self)

    with (
        mock.patch.object(Path, "stat", stat),
        mock.patch.object(Path, "read_text", read_text),
        mock.patch.object(Path, "read_bytes", read_bytes),
        mock.patch.object(atomic_file, "time", types.SimpleNamespace(sleep=waits.append)),
        mock.patch.object(atomic_file, "NAME_HIDDEN_WHILE_REPLACED", True),
    ):
        yield waits


# The waits atomic_file.while_refused makes before its last try, pinned against literals: 10, 20, 40, 80, and 160 ms.
BACK_OFF = [0.01, 0.02, 0.04, 0.08, 0.16]
# Zero-length waits, one for each of the real schedule's, so a retried action is tried as often as it is for real.
NO_WAITS = (0.0, 0.0, 0.0, 0.0, 0.0)


def without_waits(case: unittest.TestCase) -> None:
    """Make every wait of atomic_file.while_refused zero-length for the rest of `case`, for a suite whose fixtures meet
    many files that a check of a replaced file finds missing throughout; each retry still happens."""
    case.enterContext(mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS))


class PresentWhenReplacedTests(unittest.TestCase):
    """present_when_replaced of a file another process replaces, whose name Windows may hide for a moment. Holds on
    every platform, by injected absences."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "record.json"

    def test_a_file_hidden_for_a_while_is_present_after_short_waits(self) -> None:
        self.path.write_bytes(b"{}")
        for other_is_absent in (False, True):
            for tries in (0, 1, 5):
                with self.subTest(other_is_absent=other_is_absent, tries=tries):
                    with hidden_for_a_moment(self.path, tries) as waits:
                        self.assertTrue(present_when_replaced(self.path, other_is_absent=other_is_absent))
                    self.assertEqual(BACK_OFF[:tries], waits)

    def test_a_file_missing_throughout_is_none_once_the_back_off_is_spent(self) -> None:
        # The admitted form: a file no writer has made yet is none, after about a third of a second.
        for other_is_absent in (False, True):
            with self.subTest(other_is_absent=other_is_absent):
                with hidden_for_a_moment(self.path, None) as waits:
                    self.assertFalse(present_when_replaced(self.path, other_is_absent=other_is_absent))
                self.assertEqual(BACK_OFF, waits)

    def test_on_macos_and_linux_nothing_there_is_none_at_once(self) -> None:
        # A rename there never hides the name it replaces, so a missing file is not waited for.
        waits: list[float] = []
        with (
            mock.patch.object(atomic_file, "NAME_HIDDEN_WHILE_REPLACED", False),
            mock.patch.object(time, "sleep", waits.append),
        ):
            for other_is_absent in (False, True):
                self.assertFalse(present_when_replaced(self.path, other_is_absent=other_is_absent))
            self.path.write_bytes(b"{}")
            self.assertTrue(present_when_replaced(self.path))
        self.assertEqual([], waits)

    def test_windows_alone_waits_out_a_hidden_name(self) -> None:
        # Pinned against the platform, never against the flag under test.
        self.assertEqual(sys.platform == "win32", atomic_file.NAME_HIDDEN_WHILE_REPLACED)

    def test_something_else_in_its_place_is_refused_or_absent_at_once_and_never_waited_out(self) -> None:
        self.path.mkdir()
        with hidden_for_a_moment(self.path, 0) as waits:
            with self.assertRaises(file_presence.NotAFile):
                present_when_replaced(self.path)
            self.assertFalse(present_when_replaced(self.path, other_is_absent=True))
        self.assertEqual([], waits)

    def test_a_stat_that_fails_is_raised_at_once(self) -> None:
        refused = PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(self.path))
        waits: list[float] = []
        with (
            mock.patch.object(Path, "stat", side_effect=refused),
            mock.patch.object(time, "sleep", waits.append),
            self.assertRaises(PermissionError) as caught,
        ):
            present_when_replaced(self.path)
        self.assertIs(refused, caught.exception)
        self.assertEqual([], waits)


class RefusalWaitsTests(unittest.TestCase):
    def test_the_schedule_is_five_waits_of_about_a_third_of_a_second_in_all(self) -> None:
        # Pinned against literals, never against the table under test.
        self.assertEqual((0.01, 0.02, 0.04, 0.08, 0.16), atomic_file.REFUSAL_WAITS)
        self.assertAlmostEqual(0.31, sum(atomic_file.REFUSAL_WAITS))

    def test_a_suite_without_waits_tries_as_often_and_waits_zero_length(self) -> None:
        tries: list[int] = []
        waits: list[float] = []

        def refused() -> None:
            tries.append(1)
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))

        without_waits(self)
        with mock.patch.object(time, "sleep", waits.append), self.assertRaises(PermissionError):
            while_refused(refused)
        self.assertEqual((6, [0.0] * 5), (len(tries), waits))


class RefusalReasonWhenReplacedTests(unittest.TestCase):
    """refusal_reason_when_replaced of a file another process replaces: missing is waited out on Windows alone."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "insights.json"

    def test_a_file_hidden_for_a_while_is_no_refusal_after_short_waits(self) -> None:
        self.path.write_bytes(b"{}")
        with hidden_for_a_moment(self.path, 3) as waits:
            self.assertIsNone(refusal_reason_when_replaced(self.path))
        self.assertEqual(BACK_OFF[:3], waits)

    def test_a_file_missing_throughout_is_missing_once_the_back_off_is_spent_and_at_once_on_macos_and_linux(
        self,
    ) -> None:
        with hidden_for_a_moment(self.path, None) as waits:
            self.assertEqual(file_presence.MISSING, refusal_reason_when_replaced(self.path))
        self.assertEqual(BACK_OFF, waits)
        waits = []
        with (
            mock.patch.object(atomic_file, "NAME_HIDDEN_WHILE_REPLACED", False),
            mock.patch.object(time, "sleep", waits.append),
        ):
            self.assertEqual(file_presence.MISSING, refusal_reason_when_replaced(self.path))
        self.assertEqual([], waits)

    def test_something_else_in_its_place_is_refused_at_once(self) -> None:
        self.path.mkdir()
        with hidden_for_a_moment(self.path, 0) as waits:
            self.assertEqual("is not a file", refusal_reason_when_replaced(self.path))
        self.assertEqual([], waits)


class ReadRefusalsTests(unittest.TestCase):
    """read_refusals is what a read of a file tries again: on Windows a PermissionError while a replace holds the old
    file for delete, and, for a file the caller says another process replaces, a FileNotFoundError while the replace
    hides its name for a moment."""

    def test_a_replaced_file_s_read_tries_again_an_absent_name_and_any_other_read_does_not(self) -> None:
        # Pinned against literals, never against the tuple under test.
        self.assertEqual((PermissionError, FileNotFoundError), read_refusals(replaced=True))
        self.assertEqual((PermissionError,), read_refusals(replaced=False))


class CreateTests(unittest.TestCase):
    """create_bytes makes a file whole or not at all, and never replaces what is already at its target."""

    def test_a_new_file_holds_every_byte_with_its_mode_and_no_copy_beside_it(self) -> None:
        real_write = os.write

        def short_write(descriptor: int, data: Any) -> int:
            return real_write(descriptor, bytes(data[:1]))

        with tempfile.TemporaryDirectory() as temporary:
            for mode in (0o600, 0o644):
                with self.subTest(mode=oct(mode)):
                    path = Path(temporary) / "inner" / f"report-{mode:o}.md"
                    with (
                        watched_descriptors() as (opened, closes, reused),
                        mock.patch.object(os, "write", short_write),
                    ):
                        create_bytes(path, b"caf\xc3\xa9 \xff\n", mode=mode)
                    self.assertEqual(1, len(opened))
                    self.assertEqual(opened, closes)
                    self.assertEqual([], reused)
                    self.assertEqual(b"caf\xc3\xa9 \xff\n", path.read_bytes())
                    self.assertEqual(1, path.stat().st_nlink, "the copy's own name is gone")
                    if os.name != "nt":  # Windows keeps no permission bits but read-only
                        self.assertEqual(mode, stat.S_IMODE(path.stat().st_mode))
            self.assertEqual(["report-600.md", "report-644.md"], names_in(str(Path(temporary) / "inner")))

    def test_an_entry_already_at_the_target_is_never_replaced_and_no_copy_is_left(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "file.md").write_bytes(b"mine\n")
            (folder / "folder.md").mkdir()
            entries = ["file.md", "folder.md"]
            with contextlib.suppress(OSError, NotImplementedError):  # a link only where the platform lets one be made
                (folder / "nowhere.md").symlink_to(folder / "missing")
                entries.append("nowhere.md")
            for name in entries:
                with self.subTest(entry=name), self.assertRaises(FileExistsError):
                    create_bytes(folder / name, b"next\n")
                self.assertEqual(sorted(entries), names_in(temporary), "no copy is left beside the target")
            self.assertEqual(b"mine\n", (folder / "file.md").read_bytes())
            self.assertTrue((folder / "folder.md").is_dir())

    def test_each_failure_before_the_file_is_made_leaves_nothing_at_the_target_and_removes_the_copy(self) -> None:
        real_write = os.write
        writes: list[int] = []

        def write_then_fail(descriptor: int, data: Any) -> int:
            # The first write lands part of the bytes; the next fails, as a disk that fills part way does.
            writes.append(descriptor)
            if len(writes) > 1:
                raise OSError(28, "No space left on device")
            return real_write(descriptor, bytes(data[:3]))

        for name, failure, raised in (
            ("chmod", mock.patch.object(Path, "chmod", side_effect=OSError("synthetic chmod")), OSError),
            ("write part way", mock.patch.object(os, "write", write_then_fail), OSError),
            ("fsync", mock.patch.object(os, "fsync", side_effect=OSError("synthetic fsync")), OSError),
            ("link", mock.patch.object(os, "link", side_effect=OSError("synthetic link")), OSError),
            ("interrupted write", mock.patch.object(os, "write", side_effect=KeyboardInterrupt), KeyboardInterrupt),
            ("interrupted link", mock.patch.object(os, "link", side_effect=KeyboardInterrupt), KeyboardInterrupt),
        ):
            writes.clear()
            with self.subTest(failure=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                with watched_descriptors() as (opened, closes, _reused), failure, self.assertRaises(raised):
                    create_bytes(path, b"the whole report\n")
                self.assertEqual(1, len(opened))
                self.assertEqual(opened, closes)
                self.assertEqual([], names_in(temporary), "nothing at the target and no copy beside it")
                create_bytes(path, b"the whole report\n")
                self.assertEqual(b"the whole report\n", path.read_bytes(), "the next create makes it")

    def test_a_file_system_that_refuses_hard_links_leaves_no_copy_and_never_reads_as_already_there(self) -> None:
        for code, kind in (
            (errno.EPERM, PermissionError),
            (errno.ENOTSUP, OSError),
            (errno.EOPNOTSUPP, OSError),
            (errno.EINVAL, OSError),
            (errno.EXDEV, OSError),
        ):
            with self.subTest(errno=errno.errorcode[code]), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                refusal = OSError(code, os.strerror(code), "copy", "target")
                with (
                    mock.patch.object(os, "link", side_effect=refusal),
                    self.assertRaises(OSError) as raised,
                ):
                    create_bytes(path, b"the whole report\n")
                error = raised.exception
                self.assertIs(kind, type(error))
                self.assertNotIsInstance(error, FileExistsError)
                self.assertEqual(code, error.errno)
                self.assertEqual(str(path), error.filename)
                self.assertEqual(
                    f"[Errno {code}] the file system refused to link the finished copy into place: "
                    f"{os.strerror(code)}: {str(path)!r}",
                    str(error),
                )
                self.assertIs(refusal, error.__cause__)
                self.assertEqual([], names_in(temporary), "nothing at the target and no copy beside it")

    def test_a_copy_whose_name_cannot_be_removed_is_named_in_an_oserror(self) -> None:
        real_unlink = Path.unlink
        for name, linked in (("before the link", False), ("after the link", True)):
            with self.subTest(failure=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                link_failure = mock.patch.object(os, "link", side_effect=OSError("synthetic link"))
                with (
                    contextlib.nullcontext() if linked else link_failure,
                    mock.patch.object(Path, "unlink", side_effect=OSError("synthetic unlink")),
                    mock.patch.object(Path, "chmod", wraps=Path.chmod, autospec=True) as chmod,
                    self.assertRaises(UnfinishedCopyError) as raised,
                ):
                    create_bytes(path, b"the whole report\n", mode=0o644)
                copies = [item for item in Path(temporary).iterdir() if item.name != "report.md"]
                self.assertEqual(1, len(copies), "the copy stays where the error says")
                error = raised.exception
                self.assertEqual((path, copies[0], linked), (error.target, error.copy, error.made))
                self.assertEqual(1, chmod.call_count, "the copy's mode is set once and never changed after")
                if linked:
                    self.assertEqual(
                        f"{path} is made, but {copies[0]}, its copy beside it, cannot be removed: synthetic unlink",
                        str(error),
                    )
                    self.assertEqual(b"the whole report\n", path.read_bytes(), "the file made keeps its bytes")
                    if os.name != "nt":  # Windows keeps no permission bits but read-only
                        self.assertEqual(0o644, stat.S_IMODE(path.stat().st_mode))
                else:
                    self.assertEqual(
                        f"Cannot remove {copies[0]}, the unfinished copy of {path}: synthetic unlink", str(error)
                    )
                    self.assertFalse(path.exists())
                real_unlink(copies[0])

    def test_once_the_link_is_made_the_file_is_made_whatever_ends_the_copys_removal(self) -> None:
        real_unlink = Path.unlink
        for name, first, raised in (
            ("refused once", OSError(16, "Device or resource busy"), None),
            ("interrupted", KeyboardInterrupt(), KeyboardInterrupt),
        ):
            removals: list[Path] = []

            def unlink(
                self: Path, missing_ok: bool = False, first: BaseException = first, removals: list[Path] = removals
            ) -> None:
                removals.append(self)
                if len(removals) == 1:
                    raise first
                real_unlink(self, missing_ok=missing_ok)

            with self.subTest(failure=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                with mock.patch.object(Path, "unlink", unlink):
                    if raised is None:
                        create_bytes(path, b"the whole report\n")
                    else:
                        with self.assertRaises(raised):
                            create_bytes(path, b"the whole report\n")
                self.assertEqual(2, len(removals), "the copy's name is removed on the second try")
                self.assertEqual(b"the whole report\n", path.read_bytes())
                self.assertEqual(1, path.stat().st_nlink, "the copy's own name is gone")
                self.assertEqual(["report.md"], names_in(temporary))

    def test_a_copy_name_refused_for_a_while_is_removed_after_short_waits_and_one_refused_throughout_is_named(
        self,
    ) -> None:
        # Holds on every platform, by injected refusals of the copy's removal, as a file system may refuse it while
        # another reader holds the new file open, and such a reader lets go after a moment.
        real_unlink = Path.unlink
        # Any OSError is tried again, not only the PermissionError Windows gives: another file system may refuse the
        # removal as busy.
        cases: tuple[tuple[str, int | None, BaseException | None, int], ...] = (
            ("refused for a while", 5, None, errno.EACCES),
            ("busy for a while", 5, None, errno.EBUSY),
            ("refused throughout", None, None, errno.EACCES),
            ("busy throughout", None, None, errno.EBUSY),
            ("interrupted in a wait", 1, KeyboardInterrupt(), errno.EACCES),
        )
        for name, refusals, interrupt, code in cases:
            removals: list[Path] = []
            waits: list[float] = []

            def unlink(
                self: Path,
                missing_ok: bool = False,
                refusals: int | None = refusals,
                removals: list[Path] = removals,
                code: int = code,
            ) -> None:
                removals.append(self)
                if refusals is None or len(removals) <= refusals:
                    raise OSError(code, "the file is being used by another process", str(self))
                real_unlink(self, missing_ok=missing_ok)

            def wait(seconds: float, waits: list[float] = waits, interrupt: BaseException | None = interrupt) -> None:
                waits.append(seconds)
                if interrupt is not None:
                    raise interrupt

            with self.subTest(failure=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                unfinished: list[UnfinishedCopyError] = []
                with mock.patch.object(Path, "unlink", unlink), mock.patch.object(time, "sleep", wait):
                    if refusals is None:
                        with self.assertRaises(UnfinishedCopyError) as raised:
                            create_bytes(path, REPORT)
                        unfinished.append(raised.exception)
                    elif interrupt is not None:
                        with self.assertRaises(KeyboardInterrupt):
                            create_bytes(path, REPORT)
                    else:
                        create_bytes(path, REPORT)
                self.assertEqual(REPORT, path.read_bytes(), "the file made keeps its bytes")
                self.assertLess(sum(waits), 0.5, "the waits are short and few, well inside a hook's time limit")
                for error in unfinished:
                    self.assertTrue(error.made)
                    self.assertEqual([0.01, 0.02, 0.04, 0.08, 0.16], waits, "the back-off is bounded")
                    self.assertAlmostEqual(0.31, sum(waits), msg="about a third of a second in all")
                    self.assertEqual(7, len(removals), "a try after each wait, and the clean-up's")
                    self.assertEqual([error.copy] * 7, removals)
                    real_unlink(error.copy)
                if refusals is None:
                    self.assertEqual(1, len(unfinished), "a name no try removes raises UnfinishedCopyError")
                elif interrupt is not None:
                    self.assertEqual(1, len(waits))
                    self.assertEqual(2, len(removals), "the clean-up removes the copy once the wait is interrupted")
                else:
                    self.assertEqual(refusals, len(waits))
                    self.assertEqual(refusals + 1, len(removals), "the try after the last wait removes the name")
                self.assertEqual(1, path.stat().st_nlink, "the copy's own name is gone")
                self.assertEqual(["report.md"], names_in(temporary))

    def test_a_copy_name_already_gone_after_the_link_is_removed_at_once_without_a_wait(self) -> None:
        # Holds on every platform: another process removed the copy's name between the link and its removal, so the
        # removal finds nothing to remove, which is no failure and no reason to wait.
        real_link = os.link
        waits: list[float] = []

        def link_then_lose_the_copy(source: Any, target: Any, *args: Any, **kwargs: Any) -> None:
            real_link(source, target, *args, **kwargs)
            Path(source).unlink()

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.md"
            with (
                mock.patch.object(os, "link", link_then_lose_the_copy),
                mock.patch.object(time, "sleep", waits.append),
            ):
                create_bytes(path, REPORT)
            self.assertEqual([], waits, "a name already gone is removed at once")
            self.assertEqual(REPORT, path.read_bytes())
            self.assertEqual(["report.md"], names_in(temporary))

    def test_a_reader_holding_the_new_file_open_for_a_moment_keeps_no_create_from_finishing(self) -> None:
        # The race of a reader that opens the new file as soon as the link puts it in place, with a real handle, which
        # lets go at the create's first wait. Holds on every platform: where the file system removes the copy's name
        # while the reader holds the file by the target's name, as Linux, macOS, and the NTFS of CI's Windows runner all
        # do, the create never waits; where one refuses it, the create waits until the reader lets go.
        real_link, real_sleep = os.link, time.sleep
        reader = contextlib.ExitStack()
        read: list[Path] = []
        waits: list[float] = []

        def link_then_read(source: Any, target: Any, *args: Any, **kwargs: Any) -> None:
            real_link(source, target, *args, **kwargs)
            reader.callback(os.close, os.open(target, os.O_RDONLY))
            read.append(Path(target))

        def let_go_then_wait(seconds: float) -> None:
            waits.append(seconds)
            reader.close()
            real_sleep(seconds)

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.md"
            with (
                reader,
                mock.patch.object(os, "link", link_then_read),
                mock.patch.object(time, "sleep", let_go_then_wait),
            ):
                create_bytes(path, REPORT)
            self.assertEqual([path], read, "the reader opened the new file once it was in place")
            self.assertEqual(REPORT, path.read_bytes())
            self.assertEqual(1, path.stat().st_nlink, "the copy's own name is gone")
            self.assertEqual(["report.md"], names_in(temporary))

    def test_a_mode_its_owner_may_not_write_is_refused_before_a_copy_exists(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.md"
            with (
                watched_descriptors() as (opened, _closes, _reused),
                self.assertRaisesRegex(ValueError, "^create_bytes needs a mode its owner may write, not 444$"),
            ):
                create_bytes(path, b"next\n", mode=0o444)
            self.assertEqual([], opened, "no copy was made")
            self.assertEqual([], names_in(temporary))


REPORT = b"the whole report\n"

# The errnos a hard link is refused with where the file system has none, written here apart from the module's set:
# EPERM on Linux's FAT and exFAT, ENOTSUP on macOS's, EINVAL on Windows', EOPNOTSUPP and EXDEV from a network share.
NO_HARD_LINKS = (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.EXDEV)


def refused_link(code: int) -> OSError:
    return OSError(code, os.strerror(code), "copy", "target")


class ReservationTests(unittest.TestCase):
    """create_bytes with allow_empty_reservation, where the file system refuses hard links: an exclusive create
    reserves the target empty and the copy replaces it, so the file is whole or not there, or the reservation empty.
    These mock the link's refusal, so they hold on every platform."""

    def test_the_errnos_that_fall_back_are_those_that_say_the_file_system_has_no_hard_links(self) -> None:
        self.assertEqual(frozenset(NO_HARD_LINKS), NO_HARD_LINK_ERRNOS)

    def test_each_refusal_reserves_the_target_empty_and_replaces_it_whole_leaving_no_copy(self) -> None:
        real_open, real_replace = os.open, os.replace
        for code in NO_HARD_LINKS:
            reservations: list[tuple[int, int]] = []
            replaced: list[bytes] = []

            def reserve(
                opened: Any, flags: int, mode: int = 0o777, reservations: list[tuple[int, int]] = reservations
            ) -> int:
                descriptor = real_open(opened, flags, mode)
                if Path(opened).name == "report.md":  # tempfile.mkstemp opens the copy through os.open too
                    reservations.append((flags, descriptor))
                return descriptor

            def replace(source: Any, target: Any, replaced: list[bytes] = replaced) -> None:
                replaced.append(Path(target).read_bytes())
                real_replace(source, target)

            with self.subTest(errno=errno.errorcode[code]), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "inner" / "report.md"
                with (
                    watched_descriptors() as (opened, closes, reused),
                    mock.patch.object(os, "link", side_effect=refused_link(code)),
                    mock.patch.object(os, "open", reserve),
                    mock.patch.object(os, "replace", replace),
                    mock.patch.object(Path, "unlink", autospec=True) as unlink,
                ):
                    create_bytes(path, REPORT, mode=0o644, allow_empty_reservation=True)
                # Opened in binary, as Python's own open opens a file: O_BINARY is Windows' alone, and zero elsewhere.
                binary = getattr(os, "O_BINARY", 0)
                self.assertEqual([os.O_CREAT | os.O_EXCL | os.O_WRONLY | binary], [flags for flags, _ in reservations])
                self.assertEqual([b""], replaced, "the copy replaced an empty reservation")
                self.assertEqual([], unlink.call_args_list, "the replace left no name of the copy's own to remove")
                self.assertEqual(1, len(opened))
                # The reservation's descriptor may take the number the copy's freed, which the watcher counts too.
                self.assertEqual(opened + [number for _, number in reservations if number in opened], closes)
                self.assertEqual([], reused)
                self.assertEqual(REPORT, path.read_bytes())
                self.assertEqual(1, path.stat().st_nlink)
                if os.name != "nt":  # Windows keeps no permission bits but read-only
                    self.assertEqual(0o644, stat.S_IMODE(path.stat().st_mode))
                self.assertEqual(["report.md"], names_in(str(path.parent)))

    def test_a_reservation_whose_replace_is_refused_for_a_while_is_replaced_after_short_waits(self) -> None:
        # Holds on every platform, by injected refusals: a reader may hold the empty reservation open, which Windows
        # refuses to replace as it refuses any target a reader holds, so the reservation's replace waits as
        # replace_bytes' does, and one refused throughout is raised as it was with nothing left at the target.
        real_replace = Path.replace
        for refusals in (2, None):
            tries: list[Path] = []
            waits: list[float] = []

            def replace(self: Path, target: Any, refusals: int | None = refusals, tries: list[Path] = tries) -> Path:
                tries.append(self)
                if refusals is None or len(tries) <= refusals:
                    raise PermissionError(errno.EACCES, "the file is being used by another process", str(target))
                return real_replace(self, target)

            with self.subTest(refusals=refusals), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                with (
                    mock.patch.object(os, "link", side_effect=refused_link(errno.EPERM)),
                    mock.patch.object(Path, "replace", replace),
                    mock.patch.object(time, "sleep", waits.append),
                ):
                    if refusals is None:
                        with self.assertRaises(PermissionError) as raised:
                            create_bytes(path, REPORT, allow_empty_reservation=True)
                        self.assertIs(PermissionError, type(raised.exception), "the refusal is raised as it was")
                    else:
                        create_bytes(path, REPORT, allow_empty_reservation=True)
                if refusals is None:
                    self.assertEqual(([0.01, 0.02, 0.04, 0.08, 0.16], 6), (waits, len(tries)))
                    self.assertEqual([], names_in(temporary), "neither the reservation nor the copy is left")
                else:
                    self.assertEqual(([0.01, 0.02], 3), (waits, len(tries)))
                    self.assertEqual(REPORT, path.read_bytes())
                    self.assertEqual(["report.md"], names_in(temporary))

    def test_any_other_refusal_of_the_link_is_raised_without_a_reservation(self) -> None:
        for code in (errno.EACCES, errno.ENOSPC, errno.EMLINK):
            with self.subTest(errno=errno.errorcode[code]), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                with (
                    mock.patch.object(os, "link", side_effect=refused_link(code)),
                    mock.patch.object(os, "open", wraps=os.open) as opened,
                    self.assertRaises(OSError) as raised,
                ):
                    create_bytes(path, REPORT, allow_empty_reservation=True)
                self.assertEqual(code, raised.exception.errno)
                self.assertRegex(str(raised.exception), "the file system refused to link the finished copy into place")
                self.assertEqual([], [call for call in opened.call_args_list if Path(call.args[0]) == path])
                self.assertEqual([], names_in(temporary), "nothing at the target and no copy beside it")

    def test_an_entry_that_appears_at_the_target_during_the_fallback_is_never_replaced(self) -> None:
        def file(path: Path) -> None:
            path.write_bytes(b"theirs\n")

        def folder(path: Path) -> None:
            path.mkdir()

        def dangling(path: Path) -> None:
            path.symlink_to(path.parent / "missing")

        entries: list[tuple[str, Callable[[Path], None]]] = [("file", file), ("folder", folder)]
        with tempfile.TemporaryDirectory() as temporary, contextlib.suppress(OSError, NotImplementedError):
            dangling(Path(temporary) / "probe")  # a link only where the platform lets one be made
            entries.append(("link that leads nowhere", dangling))
        for name, appear in entries:
            with self.subTest(entry=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"

                def appear_then_refuse(
                    _copy: Any, _target: Any, path: Path = path, appear: Callable[[Path], None] = appear
                ) -> None:
                    # The entry appears after the link is refused and before the reservation is made.
                    appear(path)
                    raise refused_link(errno.EPERM)

                with (
                    mock.patch.object(os, "link", appear_then_refuse),
                    mock.patch.object(os, "replace", wraps=os.replace) as replace,
                    mock.patch.object(os, "open", wraps=os.open) as opened,
                    self.assertRaises(FileExistsError),
                ):
                    create_bytes(path, REPORT, allow_empty_reservation=True)
                self.assertEqual([], replace.call_args_list)
                # Never asked of the exclusive create, which on Windows follows a link and refuses a folder otherwise.
                self.assertEqual([], [call for call in opened.call_args_list if Path(call.args[0]) == path])
                self.assertEqual(["report.md"], names_in(temporary), "no copy is left beside the target")
                if name == "file":
                    self.assertEqual(b"theirs\n", path.read_bytes())
                elif name == "folder":
                    self.assertTrue(path.is_dir())
                else:
                    self.assertTrue(path.is_symlink())
                    self.assertFalse(path.exists())

    def test_each_failure_in_the_fallback_removes_the_reservation_and_the_copy_and_is_raised_as_it_was(self) -> None:
        real_close = os.close
        reserved: list[int] = []
        real_open = os.open

        def reserve(opened: Any, flags: int, mode: int = 0o777) -> int:
            descriptor = real_open(opened, flags, mode)
            if Path(opened).name == "report.md":  # tempfile.mkstemp opens the copy through os.open too
                reserved.append(descriptor)
            return descriptor

        for name, failure in (
            ("reservation", OSError(errno.EACCES, "synthetic reservation")),
            ("close", OSError(errno.EIO, "synthetic close")),
            ("replace", OSError(errno.EIO, "synthetic replace")),
            ("interrupted replace", KeyboardInterrupt()),
        ):
            reserved.clear()

            def fail_open(opened: Any, flags: int, mode: int = 0o777, failure: BaseException = failure) -> int:
                if Path(opened).name == "report.md":
                    raise failure
                return real_open(opened, flags, mode)

            def close(descriptor: int, failure: BaseException = failure) -> None:
                real_close(descriptor)
                if descriptor in reserved:
                    raise failure

            patches: dict[str, contextlib.AbstractContextManager[Any]] = {
                "reservation": mock.patch.object(os, "open", fail_open),
                "close": mock.patch.object(os, "close", close),
                "replace": mock.patch.object(os, "replace", side_effect=failure),
                "interrupted replace": mock.patch.object(os, "replace", side_effect=failure),
            }
            with self.subTest(failure=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                with (
                    mock.patch.object(os, "link", side_effect=refused_link(errno.ENOTSUP)),
                    mock.patch.object(os, "open", reserve),
                    patches[name],
                    self.assertRaises(type(failure)) as raised,
                ):
                    create_bytes(path, REPORT, allow_empty_reservation=True)
                self.assertIs(failure, raised.exception)
                self.assertEqual([], names_in(temporary), "no reservation at the target and no copy beside it")
                create_bytes(path, REPORT, allow_empty_reservation=True)
                self.assertEqual(REPORT, path.read_bytes(), "the next create makes it")

    def test_a_reservation_that_cannot_be_removed_is_named_and_the_copy_is_still_removed(self) -> None:
        real_unlink = os.unlink
        for name, copy_removable in (("copy removed", True), ("copy kept too", False)):
            with self.subTest(case=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                replace_failure = OSError(errno.EIO, "synthetic replace")

                def unlink(target: Any, *args: Any, path: Path = path, copy_removable: bool = copy_removable) -> None:
                    if Path(target) == path or not copy_removable:
                        raise OSError(errno.EBUSY, "synthetic unlink")
                    real_unlink(target, *args)

                expected = UnfinishedReservationError if copy_removable else UnfinishedCopyError
                with (
                    mock.patch.object(os, "link", side_effect=refused_link(errno.EINVAL)),
                    mock.patch.object(os, "replace", side_effect=replace_failure),
                    mock.patch.object(os, "unlink", unlink),
                    self.assertRaises(expected) as raised,
                ):
                    create_bytes(path, REPORT, allow_empty_reservation=True)
                error = raised.exception
                reservation = error.failure if isinstance(error, UnfinishedCopyError) else error
                self.assertIsInstance(reservation, UnfinishedReservationError)
                assert isinstance(reservation, UnfinishedReservationError)
                self.assertIsInstance(reservation, OSError)
                self.assertEqual(path, reservation.target)
                self.assertIs(replace_failure, reservation.failure)
                self.assertIs(reservation.removal, reservation.__cause__)
                self.assertEqual(
                    f"{path} was reserved by a create that then failed, and what is there now, its empty reservation "
                    f"or another entry, cannot be removed: [Errno {errno.EBUSY}] synthetic unlink",
                    str(reservation),
                )
                self.assertEqual(b"", path.read_bytes(), "the reservation is left empty where the error says")
                copies = [item for item in Path(temporary).iterdir() if item != path]
                if copy_removable:
                    self.assertEqual([], copies)
                else:
                    assert isinstance(error, UnfinishedCopyError)
                    self.assertEqual([error.copy], copies)
                    self.assertFalse(error.made)
                for item in Path(temporary).iterdir():
                    real_unlink(item)

    def test_a_check_of_the_reservation_that_fails_closes_it_leaves_it_and_is_raised_as_it_was(self) -> None:
        # No removal can be held to the file the create made, so the reservation stays: it may be another's entry.
        real_open, real_fstat, real_close = os.open, os.fstat, os.close
        real_lstat = Path.lstat
        for name, raised in (
            ("fstat", OSError(errno.EIO, "synthetic fstat")),
            ("lstat", OSError(errno.EIO, "synthetic lstat")),
            ("interrupted fstat", KeyboardInterrupt()),
            ("fstat, then a close that fails", OSError(errno.EIO, "synthetic fstat")),
        ):
            reserved: list[int] = []
            closed: list[int] = []

            def reserve(opened: Any, flags: int, mode: int = 0o777, reserved: list[int] = reserved) -> int:
                descriptor = real_open(opened, flags, mode)
                if Path(opened).name == "report.md":  # tempfile.mkstemp opens the copy through os.open too
                    reserved.append(descriptor)
                return descriptor

            def fstat(descriptor: int, reserved: list[int] = reserved, raised: BaseException = raised) -> Any:
                if descriptor in reserved:
                    raise raised
                return real_fstat(descriptor)

            def lstat(target: Path, raised: BaseException = raised) -> os.stat_result:
                if target.name == "report.md":
                    raise raised
                return real_lstat(target)

            def close(
                descriptor: int, reserved: list[int] = reserved, closed: list[int] = closed, case: str = name
            ) -> None:
                if descriptor in reserved:
                    closed.append(descriptor)
                real_close(descriptor)
                if descriptor in reserved and case == "fstat, then a close that fails":
                    # The descriptor is released, as a close that fails releases it, and the close then fails.
                    raise OSError(errno.EIO, "synthetic close")

            check = (
                mock.patch.object(Path, "lstat", lstat) if name == "lstat" else mock.patch.object(os, "fstat", fstat)
            )
            with self.subTest(failure=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                with (
                    mock.patch.object(os, "link", side_effect=refused_link(errno.ENOTSUP)),
                    mock.patch.object(os, "open", reserve),
                    mock.patch.object(os, "close", close),
                    check,
                    self.assertRaises(type(raised)) as caught,
                ):
                    create_bytes(path, REPORT, allow_empty_reservation=True)
                self.assertIs(raised, caught.exception)
                self.assertEqual(1, len(reserved))
                self.assertEqual(reserved, closed, "the reservation's descriptor is closed once")
                self.assertEqual(["report.md"], names_in(temporary), "the reservation, and no copy beside it")
                self.assertEqual(b"", path.read_bytes(), "what stays is the empty reservation")

    def test_an_exclusive_create_refused_while_an_entry_is_at_the_target_reads_as_already_there(self) -> None:
        # Windows refuses an exclusive create over a folder as PermissionError, not FileExistsError.
        real_open = os.open
        for name, appears in (("a folder appears", True), ("nothing there", False)):
            refusal = PermissionError(errno.EACCES, "synthetic reservation")

            def refused(
                opened: Any, flags: int, mode: int = 0o777, appears: bool = appears, refusal: OSError = refusal
            ) -> int:
                if Path(opened).name != "report.md":  # tempfile.mkstemp opens the copy through os.open too
                    return real_open(opened, flags, mode)
                if appears:
                    Path(opened).mkdir()
                raise refusal

            with self.subTest(case=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                with (
                    mock.patch.object(os, "link", side_effect=refused_link(errno.EINVAL)),
                    mock.patch.object(os, "open", refused),
                    self.assertRaises(OSError) as raised,
                ):
                    create_bytes(path, REPORT, allow_empty_reservation=True)
                if appears:
                    self.assertIs(FileExistsError, type(raised.exception))
                    self.assertEqual((errno.EEXIST, str(path)), (raised.exception.errno, raised.exception.filename))
                    self.assertIs(refusal, raised.exception.__cause__)
                    self.assertTrue(path.is_dir(), "the folder is left as it was")
                    self.assertEqual(["report.md"], names_in(temporary), "no copy beside it")
                else:
                    self.assertIs(refusal, raised.exception)
                    self.assertEqual([], names_in(temporary))

    def test_the_clean_up_removes_whatever_is_left_at_the_target_and_never_misreports_it(self) -> None:
        real_replace = os.replace

        def gone(_source: Any, target: Any) -> None:
            # Another process removed the reservation; the replace then fails, and the clean-up finds nothing.
            Path(target).unlink()
            raise OSError(errno.EIO, "synthetic replace")

        def made_then_interrupted(source: Any, target: Any) -> None:
            # The replace is made, and an interrupt lands as it returns.
            real_replace(source, target)
            raise KeyboardInterrupt

        for name, replace, raised in (
            ("reservation already gone", gone, OSError),
            ("interrupted once the copy is in place", made_then_interrupted, KeyboardInterrupt),
        ):
            with self.subTest(case=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.md"
                with (
                    mock.patch.object(os, "link", side_effect=refused_link(errno.ENOTSUP)),
                    mock.patch.object(os, "replace", replace),
                    self.assertRaises(raised) as caught,
                ):
                    create_bytes(path, REPORT, allow_empty_reservation=True)
                self.assertNotIsInstance(caught.exception, UnfinishedReservationError)
                self.assertEqual([], names_in(temporary), "nothing at the target and no copy beside it")

    def test_an_entry_put_in_the_reservations_place_that_cannot_be_removed_is_reported_as_another_entry(self) -> None:
        failure = OSError(errno.EIO, "synthetic replace")

        def folder_instead(_source: Any, target: Any) -> None:
            # Another process put a folder where the reservation was; the replace then fails.
            Path(target).unlink()
            Path(target).mkdir()
            raise failure

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.md"
            with (
                mock.patch.object(os, "link", side_effect=refused_link(errno.EPERM)),
                mock.patch.object(os, "replace", folder_instead),
                self.assertRaises(UnfinishedReservationError) as raised,
            ):
                create_bytes(path, REPORT, allow_empty_reservation=True)
            error = raised.exception
            self.assertIs(failure, error.failure)
            self.assertIs(error.removal, error.__cause__)
            self.assertIn("its empty reservation or another entry, cannot be removed", str(error))
            self.assertTrue(path.is_dir(), "the folder is left as it was")
            self.assertEqual(["report.md"], names_in(temporary), "no copy beside it")


# How a link reaches the target, each a case of LinkAtTheTargetTests.
OWN_CREATE = "the platform's own create"
FOLLOWING_CREATE = "a create that follows the link"
RETARGETED = "the link retargeted"
FOLLOWED_KEPT = "the followed file cannot be removed"
LINK_REPLACES = "a link replaces the reservation before a failed replace"
CHECK_SWAP = "a link replaces the reservation as its check fails"
# The cases in which the link is put at the target only after the reservation is made.
LATE_LINKS = (LINK_REPLACES, CHECK_SWAP)


@LINKABLE
class LinkAtTheTargetTests(unittest.TestCase):
    """A symbolic link put at the target while the fallback runs is refused or left alone, never written through or
    removed. The cases with a create that follows the link emulate Windows' exclusive create, so they hold on every
    platform; the platform's own create follows the link only on Windows."""

    def prepare(self) -> None:
        """Fresh folders for one case, so what a case that fails leaves behind never reaches the next."""
        folders = [tempfile.TemporaryDirectory() for _ in range(2)]
        for folder in folders:
            self.addCleanup(folder.cleanup)
        # Resolved, so a folder Windows names by its short 8.3 form reads as the long form readlink gives back.
        self.folder = Path(folders[0].name).resolve()
        self.path = self.folder / "report.md"
        self.leads_to = Path(folders[1].name).resolve() / "missing.md"
        self.theirs = Path(folders[1].name).resolve() / "theirs.md"
        self.theirs.write_bytes(b"theirs\n")
        self.kept = OSError(errno.EBUSY, "synthetic unlink", str(self.leads_to))
        self.failure = OSError(errno.EIO, "synthetic replace")
        self.check_failure = OSError(errno.EIO, "synthetic fstat")

    def patches(self, case: str) -> list[contextlib.AbstractContextManager[Any]]:
        real_open, real_occupied, real_unlink = os.open, is_occupied, Path.unlink
        looks: list[Path] = []

        def appear_then_refuse(_copy: Any, _target: Any) -> None:
            if case not in LATE_LINKS:
                self.path.symlink_to(self.leads_to)
            raise refused_link(errno.EPERM)

        def look(target: Path) -> bool:
            # The first look finds nothing, as when the link is put there just after it.
            looks.append(target)
            return False if len(looks) == 1 else real_occupied(target)

        def create(opened: Any, flags: int, mode: int = 0o777) -> int:
            if Path(opened) != self.path or case in (OWN_CREATE, *LATE_LINKS):
                return real_open(opened, flags, mode)
            # Create through the link, as Windows' exclusive create does.
            descriptor = real_open(self.path.resolve(), flags, mode)
            if case == RETARGETED:
                self.path.unlink()
                self.path.symlink_to(self.theirs)
            return descriptor

        def unlink(target: Path, missing_ok: bool = False) -> None:
            if without_extended_prefix(target) == without_extended_prefix(self.leads_to.resolve()):
                raise self.kept
            real_unlink(target, missing_ok=missing_ok)

        def replace(_source: Any, _target: Any) -> None:
            # Another process puts a link where the reservation was; the replace then fails.
            self.path.unlink()
            self.path.symlink_to(self.theirs)
            raise self.failure

        patches: list[contextlib.AbstractContextManager[Any]] = [
            mock.patch.object(os, "link", appear_then_refuse),
            mock.patch("atomic_file.is_occupied", look),
            mock.patch.object(os, "open", create),
        ]
        if case == FOLLOWED_KEPT:
            patches.append(mock.patch.object(Path, "unlink", unlink))
        if case == LINK_REPLACES:
            patches.append(mock.patch.object(os, "replace", replace))
        if case == CHECK_SWAP:
            patches += self.check_swap_patches()
        return patches

    def check_swap_patches(self) -> list[contextlib.AbstractContextManager[Any]]:
        real_fstat, real_close = os.fstat, os.close
        swapped: list[int] = []

        def fstat(descriptor: int) -> os.stat_result:
            if (
                self.path.exists()
                and not self.path.is_symlink()
                and os.path.samestat(real_fstat(descriptor), self.path.lstat())
            ):
                # The check fails, and another process puts a link where the reservation was once it is closed,
                # since Windows removes no file a process holds open.
                swapped.append(descriptor)
                raise self.check_failure
            return real_fstat(descriptor)

        def close(descriptor: int) -> None:
            real_close(descriptor)
            if descriptor in swapped:
                swapped.remove(descriptor)
                self.path.unlink()
                self.path.symlink_to(self.theirs)

        return [mock.patch.object(os, "fstat", fstat), mock.patch.object(os, "close", close)]

    def test_the_platforms_own_exclusive_create_follows_a_link_to_nothing_on_windows_alone(self) -> None:
        # The fact create_exclusive's look and check stand on: Windows' exclusive create makes the file a link to
        # nothing leads to, where Linux and macOS refuse any entry at the path, a link included.
        self.prepare()
        self.path.symlink_to(self.leads_to)
        follows = sys.platform == "win32"
        try:
            os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            self.assertFalse(follows, "Windows' exclusive create made nothing through the link")
        self.assertEqual(follows, self.leads_to.exists())

    def test_create_exclusive_refuses_a_link_to_nothing_and_creates_nothing_where_it_leads(self) -> None:
        self.prepare()
        self.path.symlink_to(self.leads_to)
        for flags in (os.O_WRONLY, os.O_RDWR):
            with self.subTest(flags=flags):
                with self.assertRaises(FileExistsError) as raised:
                    atomic_file.create_exclusive(self.path, flags)
                self.assertEqual(str(self.path), raised.exception.filename)
                self.assertFalse(self.leads_to.exists(), "nothing is made where the link leads")
                self.assertTrue(self.path.is_symlink())

    def test_a_clean_up_whose_target_s_name_is_gone_at_any_one_look_finds_nothing_to_remove(self) -> None:
        self.prepare()
        clean_ups: dict[str, Callable[[os.stat_result], None]] = {
            "reservation": lambda _reserved: atomic_file._remove_reservation(self.path, self.failure),
            "followed": lambda reserved: atomic_file._remove_followed(self.path, reserved),
        }
        for name, clean_up in clean_ups.items():
            looked = 0
            for hidden in range(1, 9):
                with self.subTest(name, hidden=hidden):
                    self.path.touch()
                    reserved = self.path.lstat()
                    with hidden_at_look(self.path, hidden) as looks:
                        clean_up(reserved)
                    looked += len(looks) >= hidden
            self.assertGreater(looked, 0, "no look at the target was ever hidden")

    def test_create_exclusive_opens_what_it_made_with_the_flags_given(self) -> None:
        self.prepare()
        descriptor = atomic_file.create_exclusive(self.path, os.O_RDWR)
        try:
            os.write(descriptor, b"x")
            os.lseek(descriptor, 0, os.SEEK_SET)
            self.assertEqual(b"x", os.read(descriptor, 1), "opened for reading and writing")
        finally:
            os.close(descriptor)
        self.assertFalse(self.path.is_symlink())

    def test_a_link_put_at_the_target_is_refused_or_left_and_never_written_through_or_removed(self) -> None:
        for case in (OWN_CREATE, FOLLOWING_CREATE, RETARGETED, FOLLOWED_KEPT, LINK_REPLACES, CHECK_SWAP):
            with self.subTest(case=case):
                self.prepare()
                error = {FOLLOWED_KEPT: self.kept, LINK_REPLACES: self.failure, CHECK_SWAP: self.check_failure}.get(
                    case
                )
                with contextlib.ExitStack() as stack:
                    for patch in self.patches(case):
                        stack.enter_context(patch)
                    with self.assertRaises(OSError) as raised:
                        create_bytes(self.path, REPORT, allow_empty_reservation=True)
                if error is None:
                    self.assertIs(FileExistsError, type(raised.exception))
                else:
                    self.assertIs(error, raised.exception)
                self.assertTrue(self.path.is_symlink(), "the link is left at the target")
                self.assertEqual(["report.md"], names_in(str(self.folder)), "no copy beside it")
                self.assertEqual(b"theirs\n", self.theirs.read_bytes(), "a file the create did not make is left alone")
                if case in (RETARGETED, FOLLOWED_KEPT):
                    # The file made through the link is left where the error, or the link it lost, says.
                    self.assertEqual(b"", self.leads_to.read_bytes())
                else:
                    self.assertFalse(self.leads_to.exists(), "nothing is left where the link leads")
                # Windows may give a link's target back in its extended-length form, which names the same place.
                self.assertEqual(
                    self.theirs if case in (RETARGETED, *LATE_LINKS) else self.leads_to,
                    without_extended_prefix(self.path.readlink()),
                )


# The exit status hdiutil gives a detach while the volume is busy, EBUSY's number on macOS, as a volume macOS is still
# releasing is for a moment after a test's last file on it closes.
HDIUTIL_BUSY = 16
# The waits, in seconds, before each new try to detach a test volume hdiutil reports busy: a few, doubling, so a volume
# that stays busy is given up on within about ten seconds.
DETACH_BUSY_WAITS = (0.5, 1.0, 2.0, 4.0)


def hdiutil_refusal(command: list[str]) -> tuple[int | None, str] | None:
    """Run the hdiutil `command` and return None once it succeeds, or its exit status, None for one that ran out its
    time limit, and why it failed. It raises nothing hdiutil answers."""
    try:
        result = subprocess.run(command, check=False, capture_output=True, timeout=120)
    except subprocess.TimeoutExpired:
        return None, f"hdiutil {command[1]} did not finish within 120 seconds"
    if result.returncode == 0:
        return None
    stderr = result.stderr.decode("utf-8", "replace").strip()
    return result.returncode, f"hdiutil {command[1]} exited with status {result.returncode}: {stderr}"


def detach_volume(mount: Path) -> str | None:
    """Detach the test volume at `mount`, trying again after each wait of DETACH_BUSY_WAITS while hdiutil reports it
    busy, and return None once it is detached, or why it is not. It raises nothing hdiutil answers, so a teardown that
    calls it neither fails a check that passed nor hides one that failed."""
    detach = ["hdiutil", "detach", "-quiet", "-force", str(mount)]
    for wait in (*DETACH_BUSY_WAITS, None):
        refusal = hdiutil_refusal(detach)
        if refusal is None:
            return None
        status, reason = refusal
        if status != HDIUTIL_BUSY or wait is None:
            return reason
        time.sleep(wait)
    raise AssertionError("unreachable: the last try returns")


def report_apart(report: str) -> None:
    """Report what is not a test's verdict: as a line the validation runner keeps from a suite that passes, and as a
    warning pytest's summary lists when the suite runs on its own."""
    report = flat_text(report)
    print(note_line(report), flush=True)
    warnings.warn(report, stacklevel=3)


def report_volume_left(file_system: str, mount: Path, reason: str) -> None:
    """Report a test volume detach_volume could not detach, apart from the test's verdict."""
    report_apart(f"the {file_system} test volume at {mount} stays attached: {reason}")


@contextlib.contextmanager
def attached_volume(file_system: str) -> Iterator[Path]:
    """The folder a new test volume of `file_system`, such as MS-DOS or ExFAT, is attached at, made from a disk image
    in a temporary folder of its own and detached when the block ends. The one way each suite attaches a test volume,
    so none decides a result its checks did not: a create or attach hdiutil refuses, as a loaded runner may, skips
    the block's test with hdiutil's answer, and a detach that fails is reported apart from the verdict."""
    # A volume that stays attached keeps its mount folder from being removed, so the folder's clean-up leaves what it
    # cannot remove, and the report names the volume.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        folder = Path(temporary).resolve()
        image = folder / "volume.dmg"
        mount = folder / "mount"
        mount.mkdir()
        create = ["hdiutil", "create", "-quiet", "-size", "8m", "-fs", file_system, "-volname", "PROBE", str(image)]
        refusal = hdiutil_refusal(create)
        if refusal is None:
            attach = ["hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(mount), str(image)]
            refusal = hdiutil_refusal(attach)
            # An attach that ran out its time limit may still have attached the volume.
            if refusal is not None and os.path.ismount(mount) and (reason := detach_volume(mount)) is not None:
                report_volume_left(file_system, mount, reason)
        if refusal is not None:
            report = f"the {file_system} test volume was not made, so its checks did not run: {refusal[1]}"
            report_apart(report)
            raise unittest.SkipTest(flat_text(report))
        try:
            yield mount
        finally:
            # Reported apart from the checks, so a detach that fails neither fails the test nor hides the failure of
            # a check.
            if (reason := detach_volume(mount)) is not None:
                report_volume_left(file_system, mount, reason)


class DetachVolumeTests(unittest.TestCase):
    """The teardown of every test volume attached_volume attaches, held on every platform by a stand-in for hdiutil."""

    def detach(self, statuses: list[int | None]) -> tuple[str | None, list[float], int]:
        """detach_volume where hdiutil answers each try with the next of `statuses`, None for a try that runs out
        its time limit, and the waits it took and the tries it made."""
        answers = iter(statuses)
        tries: list[list[str]] = []
        waits: list[float] = []

        def run(command: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
            tries.append(command)
            status = next(answers)
            if status is None:
                raise subprocess.TimeoutExpired(command, 120)
            return subprocess.CompletedProcess(command, status, b"", b"hdiutil: couldn't eject - Resource busy\n")

        with mock.patch.object(subprocess, "run", run), mock.patch.object(time, "sleep", waits.append):
            reason = detach_volume(Path("mount"))
        self.assertEqual([["hdiutil", "detach", "-quiet", "-force", "mount"]] * len(tries), tries)
        return reason, waits, len(tries)

    def test_a_volume_busy_for_a_while_is_detached_once_it_is_free(self) -> None:
        self.assertEqual((None, [0.5, 1.0], 3), self.detach([HDIUTIL_BUSY, HDIUTIL_BUSY, 0]))
        self.assertEqual((None, [], 1), self.detach([0]))

    def test_a_detach_that_never_succeeds_is_returned_as_a_reason_and_never_raised(self) -> None:
        reason, waits, tries = self.detach([HDIUTIL_BUSY] * 5)
        self.assertEqual("hdiutil detach exited with status 16: hdiutil: couldn't eject - Resource busy", reason)
        self.assertEqual(([0.5, 1.0, 2.0, 4.0], 5), (waits, tries))
        self.assertLessEqual(sum(waits), 10, "a volume that stays busy is given up on within about ten seconds")
        reason, waits, tries = self.detach([1])
        self.assertEqual("hdiutil detach exited with status 1: hdiutil: couldn't eject - Resource busy", reason)
        self.assertEqual(([], 1), (waits, tries), "only a busy volume is tried again")
        self.assertEqual(
            ("hdiutil detach did not finish within 120 seconds", [0.5], 2), self.detach([HDIUTIL_BUSY, None])
        )

    def test_a_volume_left_attached_is_reported_on_one_marked_line_and_as_a_warning(self) -> None:
        # test_job_pool.py runs this report through the validation runner and finds it kept.
        reason = "hdiutil detach exited with status 16: hdiutil: couldn't eject\n  Resource busy"
        with (
            contextlib.redirect_stdout(io.StringIO()) as printed,
            warnings.catch_warnings(record=True) as warned,
        ):
            warnings.simplefilter("always")
            report_volume_left("MS-DOS", Path("mount"), reason)
        report = (
            f"the MS-DOS test volume at {Path('mount')} stays attached: "
            "hdiutil detach exited with status 16: hdiutil: couldn't eject Resource busy"
        )
        self.assertEqual(f"{NOTE_MARKER}{report}\n", printed.getvalue(), "one line, whatever the reason holds")
        self.assertEqual([report], [str(warning.message) for warning in warned])
        self.assertEqual([UserWarning], [warning.category for warning in warned])


class AttachedVolumeTests(unittest.TestCase):
    """How every suite makes, attaches, and detaches a test volume, held on every platform by a stand-in for hdiutil
    that answers each step with the status `answers` gives it, None for one that runs out its time limit."""

    def attach(
        self, answers: dict[str, list[int | None]], *, mounted: bool = False, fails: bool = False
    ) -> tuple[list[str], str, str | None]:
        """The hdiutil steps attached_volume ran, the notes it printed, and the reason it skipped the block, or None
        when the block ran; the block raises an AssertionError when `fails`, which must reach the caller."""
        steps: list[str] = []
        folders: list[Path] = []

        def run(command: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
            steps.append(command[1])
            status = answers[command[1]].pop(0)
            if status is None:
                raise subprocess.TimeoutExpired(command, 120)
            return subprocess.CompletedProcess(command, status, b"", f"hdiutil: {command[1]} failed\n".encode())

        skipped = None
        with (
            mock.patch.object(subprocess, "run", run),
            mock.patch.object(time, "sleep"),
            mock.patch.object(os.path, "ismount", return_value=mounted),
            contextlib.redirect_stdout(io.StringIO()) as printed,
            warnings.catch_warnings(record=True),
        ):
            warnings.simplefilter("always")
            try:
                with attached_volume("ExFAT") as mount:
                    folders.append(mount)
                    self.assertEqual("mount", mount.name)
                    self.assertTrue(mount.is_dir(), "the mount folder exists while the block runs")
                    self.assertEqual(mount.resolve(), mount, "the folder is given resolved")
                    if fails:
                        raise AssertionError("a check failed")
            except unittest.SkipTest as skip:
                skipped = str(skip)
        for folder in folders:
            self.assertFalse(folder.parent.exists(), "the temporary folder is removed")
        self.assertEqual(skipped is None, bool(folders), "the block runs exactly when it is not skipped")
        return steps, printed.getvalue(), skipped

    def test_a_volume_made_and_attached_runs_the_block_and_is_detached_after_it(self) -> None:
        steps, printed, skipped = self.attach({"create": [0], "attach": [0], "detach": [0]})
        self.assertEqual((["create", "attach", "detach"], "", None), (steps, printed, skipped))

    def test_a_create_hdiutil_refuses_skips_the_block_with_its_answer_and_notes_it(self) -> None:
        reason = "the ExFAT test volume was not made, so its checks did not run: "
        for status, answer in (
            (1, "hdiutil create exited with status 1: hdiutil: create failed"),
            (None, "hdiutil create did not finish within 120 seconds"),
        ):
            with self.subTest(status=status):
                steps, printed, skipped = self.attach({"create": [status]})
                self.assertEqual((["create"], reason + answer), (steps, skipped), "nothing to attach or detach")
                self.assertEqual(f"{NOTE_MARKER}{reason}{answer}\n", printed, "the skip is a note the runner keeps")

    def test_an_attach_hdiutil_refuses_skips_the_block_and_detaches_only_what_it_attached(self) -> None:
        reason = "the ExFAT test volume was not made, so its checks did not run: "
        refused = "hdiutil attach exited with status 1: hdiutil: attach failed"
        steps, printed, skipped = self.attach({"create": [0], "attach": [1]})
        self.assertEqual((["create", "attach"], reason + refused), (steps, skipped))
        self.assertEqual(f"{NOTE_MARKER}{reason}{refused}\n", printed)
        timed_out = "hdiutil attach did not finish within 120 seconds"
        steps, printed, skipped = self.attach({"create": [0], "attach": [None], "detach": [0]}, mounted=True)
        self.assertEqual((["create", "attach", "detach"], reason + timed_out), (steps, skipped))
        self.assertEqual(f"{NOTE_MARKER}{reason}{timed_out}\n", printed)

    def test_a_detach_that_fails_is_a_note_and_never_decides_the_verdict(self) -> None:
        steps, printed, skipped = self.attach({"create": [0], "attach": [0], "detach": [HDIUTIL_BUSY] * 5})
        self.assertEqual((["create", "attach", *["detach"] * 5], None), (steps, skipped), "a passing block passes")
        self.assertIn("test volume at", printed)
        self.assertIn("stays attached: hdiutil detach exited with status 16: hdiutil: detach failed", printed)
        self.assertTrue(printed.startswith(NOTE_MARKER))
        self.assertEqual(1, printed.count("\n"))
        with self.assertRaisesRegex(AssertionError, "^a check failed$"):
            self.attach({"create": [0], "attach": [0], "detach": [1]}, fails=True)


@unittest.skipUnless(sys.platform == "darwin", "only macOS makes and mounts a FAT image without privileges")
class RealFileSystemWithoutHardLinksTests(unittest.TestCase):
    """create_bytes on a real FAT and exFAT volume, which refuse hard links, attached from a disk image."""

    def test_a_volume_without_hard_links_refuses_by_default_and_reserves_when_allowed(self) -> None:
        for file_system in ("MS-DOS", "ExFAT"):
            with self.subTest(file_system=file_system), attached_volume(file_system) as mount:
                self._check_volume(mount)

    def _check_volume(self, volume: Path) -> None:
        def names() -> set[str]:
            # macOS keeps a file's metadata in a "._" file beside it on a volume that has no place for it.
            return {name for name in names_in(str(volume)) if not name.startswith("._")}

        before = names()
        path = volume / "report.md"
        with self.assertRaises(OSError) as raised:
            create_bytes(path, REPORT)
        self.assertNotIsInstance(raised.exception, FileExistsError)
        self.assertIn(raised.exception.errno, NO_HARD_LINKS)
        self.assertEqual(before, names(), "nothing at the target and no copy beside it")
        create_bytes(path, REPORT, allow_empty_reservation=True)
        self.assertEqual(REPORT, path.read_bytes())
        self.assertEqual(before | {"report.md"}, names(), "no copy beside it")
        with self.assertRaises(FileExistsError):
            create_bytes(path, b"next\n", allow_empty_reservation=True)
        self.assertEqual(REPORT, path.read_bytes())
        self.assertEqual(before | {"report.md"}, names(), "no copy beside it")


@contextlib.contextmanager
def hidden_at_look(path: Path, number: int) -> Iterator[list[str]]:
    """Hide the name `path` from the look at it of that number, counted from 1, as a name another process is replacing
    is hidden on Windows, yielding the looks made, one entry for each."""
    looks: list[str] = []

    def hiding(look: Callable[..., os.stat_result]) -> Callable[..., os.stat_result]:
        def looked(asked: Any, *arguments: Any, **options: Any) -> os.stat_result:
            if isinstance(asked, (str, os.PathLike)) and Path(asked) == path:
                looks.append(str(asked))
                if len(looks) == number:
                    raise FileNotFoundError(errno.ENOENT, "hidden", str(path))
            return look(asked, *arguments, **options)

        return looked

    with mock.patch.object(os, "stat", hiding(os.stat)), mock.patch.object(os, "lstat", hiding(os.lstat)):
        yield looks


class ReadOnlyTargetTests(unittest.TestCase):
    """A read-only target is refused before a copy exists, the same way on every platform: Windows cannot replace
    one, and Linux would replace it silently. TemporaryDirectory removes a read-only file it holds."""

    def read_only_file(self, folder: str, name: str) -> Path:
        path = Path(folder) / name
        path.write_bytes(b"previous\n")
        path.chmod(stat.S_IREAD)
        return path

    def test_a_read_only_target_is_refused_before_a_copy_exists_and_left_as_it_was(self) -> None:
        for mode_of in ("its own mode", "the default mode"):
            with self.subTest(mode=mode_of), tempfile.TemporaryDirectory() as temporary:
                path = self.read_only_file(temporary, "Foo.cs")
                mode = stat.S_IMODE(path.stat().st_mode) if mode_of == "its own mode" else 0o600
                with (
                    mock.patch.object(tempfile, "mkstemp", wraps=tempfile.mkstemp) as mkstemp,
                    self.assertRaises(ReadOnlyTargetError) as raised,
                ):
                    replace_bytes(path, b"next\n", mode=mode)
                mkstemp.assert_not_called()
                self.assertIsInstance(raised.exception, PermissionError)
                self.assertEqual(path, raised.exception.target)
                self.assertEqual("the file is read-only; make it writable to replace it", raised.exception.strerror)
                self.assertEqual(str(path), raised.exception.filename)
                self.assertEqual(b"previous\n", path.read_bytes())
                self.assertEqual(["Foo.cs"], names_in(temporary))
                self.assertFalse(path.stat().st_mode & stat.S_IWUSR, "the target keeps its read-only mode")

    def test_a_target_read_only_only_through_a_link_is_read_only(self) -> None:
        writable = os.stat_result((stat.S_IFLNK | 0o777, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        read_only = os.stat_result((stat.S_IFREG | 0o444, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        for name, link, target, expected in (
            ("writable link to a read-only file", writable, read_only, True),
            ("writable link to a writable file", writable, writable, False),
            ("read-only entry", read_only, writable, True),
            ("link that leads nowhere", writable, FileNotFoundError(), False),
        ):

            def fake_stat(path: Any, *, follow_symlinks: bool = True, link: Any = link, target: Any = target) -> Any:
                result = target if follow_symlinks else link
                if isinstance(result, BaseException):
                    raise result
                return result

            with self.subTest(case=name), mock.patch.object(Path, "stat", fake_stat):
                self.assertIs(expected, is_read_only(Path("entry")))
        with tempfile.TemporaryDirectory() as temporary:
            self.assertFalse(is_read_only(Path(temporary) / "missing"))

    def test_a_writable_target_whose_name_is_hidden_at_any_one_look_is_still_replaced(self) -> None:
        # Windows may hide the name of a file another process is replacing, for a moment.
        asks: tuple[tuple[str, Callable[[Path], object]], ...] = (
            ("replace", lambda path: replace_bytes(path, b"next\n")),
            ("replace of the entry itself", lambda path: replace_bytes(path, b"next\n", follow_link=False)),
            ("check", refuse_unwritable),
            ("check of the entry itself", lambda path: refuse_unwritable(path, follow_link=False)),
        )
        for name, ask in asks:
            hidden, reached = 0, True
            while reached:
                hidden += 1
                with self.subTest(name, hidden=hidden), tempfile.TemporaryDirectory() as temporary:
                    path = Path(temporary) / "state.json"
                    path.write_bytes(b"previous\n")
                    with hidden_at_look(path, hidden) as looks:
                        ask(path)
                    reached = len(looks) >= hidden
                    self.assertEqual(b"next\n" if name.startswith("replace") else b"previous\n", path.read_bytes())
                    self.assertEqual(["state.json"], names_in(temporary))
            self.assertGreater(hidden, 1, "no look at the target was ever hidden")

    def test_a_copy_given_a_read_only_mode_is_made_writable_and_removed_when_the_replace_fails(self) -> None:
        # Linux removes a read-only file as readily as any other and Windows refuses to, so the mode the copy has as
        # it is removed is read on every platform rather than left to Windows alone to show.
        modes: list[int] = []
        real_unlink = Path.unlink

        def unlink(self: Path, missing_ok: bool = False) -> None:
            modes.append(stat.S_IMODE(self.stat().st_mode))
            real_unlink(self, missing_ok=missing_ok)

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            path.write_bytes(b"previous\n")
            with (
                mock.patch.object(Path, "replace", side_effect=OSError("synthetic replace")),
                mock.patch.object(Path, "unlink", unlink),
                self.assertRaisesRegex(OSError, "^synthetic replace$") as raised,
            ):
                replace_bytes(path, b"next\n", mode=0o444)
            self.assertIs(OSError, type(raised.exception))
            self.assertEqual(1, len(modes))
            self.assertTrue(modes[0] & stat.S_IWUSR, f"the copy is writable as it is removed: {modes[0]:o}")
            self.assertEqual(b"previous\n", path.read_bytes())
            self.assertEqual(["state.json"], names_in(temporary), "the read-only copy is removed")

    def test_a_new_file_may_be_given_a_read_only_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            replace_bytes(path, b"next\n", mode=0o444)
            self.assertEqual(b"next\n", path.read_bytes())
            self.assertFalse(path.stat().st_mode & stat.S_IWUSR)
            self.assertEqual(["state.json"], names_in(temporary))
