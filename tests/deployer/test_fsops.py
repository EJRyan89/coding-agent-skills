"""The filesystem operations every deployer change goes through, on their own."""

from __future__ import annotations

import errno
import io
import os
import stat
import sys
import tarfile
import tempfile
import unittest
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))


import atomic_file
import ctypes_bindings
import file_presence
import tree_removal
from harness import NO_WAITS, make_directory_link

from deployer import fsops, platform_support

# The audit events a test records while RECORDING holds an item: an audit hook stays for the whole process, so it
# records nothing outside the test that asks for it.
RECORDED: list[tuple[str, tuple[object, ...]]] = []
RECORDING: list[bool] = []


def _record(event: str, arguments: tuple[object, ...]) -> None:
    if RECORDING and event == "os.rename":
        RECORDED.append((event, arguments))


sys.addaudithook(_record)


def _patch(test: unittest.TestCase, patcher: Any) -> None:
    patcher.start()
    test.addCleanup(patcher.stop)


class FilesystemOperationTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="deploy-fsops.")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def read_only(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(stat.S_IREAD)
        self.addCleanup(self.writable_again, path)
        return path

    def writable_again(self, path: Path) -> None:
        """Restore write access if a test fails, so the temporary directory can still be cleaned up."""
        if path.exists():
            path.chmod(stat.S_IREAD | stat.S_IWRITE)

    def tree(self, path: Path) -> dict[str, str]:
        """Each file under path, or path itself, with its text."""
        files = [path] if path.is_file() else sorted(path.rglob("*"))
        return {item.relative_to(self.root).as_posix(): item.read_text(encoding="utf-8") for item in files}

    def held(self, *paths: Path) -> dict[str, dict[str, str]]:
        return {path.name: self.tree(path) for path in paths}

    def move_targets(self) -> list[tuple[str, Path, Path]]:
        """A source and an existing destination for each shape a move meets: file onto file, directory onto a
        directory with contents, directory onto an empty one, and file onto a directory."""
        (self.root / "new.txt").write_text("new\n", encoding="utf-8")
        (self.root / "old.txt").write_text("old\n", encoding="utf-8")
        for name in ("new-skill", "old-skill"):
            (self.root / name).mkdir()
            (self.root / name / "SKILL.md").write_text(f"{name}\n", encoding="utf-8")
        (self.root / "empty").mkdir()
        return [
            ("file onto file", self.root / "new.txt", self.root / "old.txt"),
            ("directory onto directory", self.root / "new-skill", self.root / "old-skill"),
            ("directory onto empty directory", self.root / "new-skill", self.root / "empty"),
            ("file onto directory", self.root / "new.txt", self.root / "old-skill"),
        ]

    def test_move_renames_onto_a_free_destination(self) -> None:
        (self.root / "new.txt").write_text("new\n", encoding="utf-8")
        fsops.move(self.root / "new.txt", self.root / "moved.txt")
        self.assertFalse((self.root / "new.txt").exists())
        self.assertEqual("new\n", (self.root / "moved.txt").read_text(encoding="utf-8"))

    def test_move_never_replaces_an_existing_destination(self) -> None:
        for shape, source, destination in self.move_targets():
            with self.subTest(shape):
                before = self.held(source, destination)
                with self.assertRaises(FileExistsError) as raised:
                    fsops.move(source, destination)
                self.assertEqual(before, self.held(source, destination))
                self.assertEqual((errno.EEXIST, str(destination)), (raised.exception.errno, raised.exception.filename))
                # In the check's words on every platform, whichever rename refused, as the dry run's preview words it.
                self.assertEqual(self.check_s_words(), raised.exception.strerror)

    def test_move_never_replaces_a_destination_made_after_its_check(self) -> None:
        # The check reads nothing there, standing for a destination another program made just after it: the rename
        # itself must refuse it, as Windows' does, renamex_np's RENAME_EXCL on macOS, and renameat2's
        # RENAME_NOREPLACE on Linux. Each shape gets a folder of its own, so a move that went through leaves the next
        # shape's source in place.
        base = self.root
        shapes = len(self.move_targets()) + (0 if platform_support.WINDOWS else 1)
        for index in range(shapes):
            self.root = base / str(index)
            self.root.mkdir()
            targets = self.move_targets()
            if not platform_support.WINDOWS:
                (self.root / "dangling").symlink_to(self.root / "nowhere")
                targets.append(("file onto a link to nothing", self.root / "new.txt", self.root / "dangling"))
            shape, source, destination = targets[index]
            with self.subTest(shape), mock.patch.object(file_presence, "is_occupied", return_value=False):
                before = self.held(source, destination)
                with self.assertRaises(FileExistsError) as raised:
                    fsops.move(source, destination)
                self.assertEqual(before, self.held(source, destination))
                self.assertEqual(errno.EEXIST, raised.exception.errno)
                self.assertEqual(str(destination), raised.exception.filename)

    def test_move_refuses_an_existing_destination_where_no_rename_refusing_one_is_available(self) -> None:
        # The fallback: no no-replace rename here, and a POSIX rename, which Path.replace stands for on every platform,
        # replaces a file or an empty directory, so the check before it refuses one, naming the destination.
        def replacing_rename(path: Path, target: Path) -> None:
            path.replace(target)

        with (
            mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("none here")),
            mock.patch.object(Path, "rename", replacing_rename),
        ):
            _, source, destination = self.move_targets()[0]
            before = self.held(source, destination)
            with (
                mock.patch.object(platform_support, "RENAME_REPLACES", True),
                self.assertRaises(FileExistsError) as raised,
            ):
                fsops.move(source, destination)
            self.assertEqual(before, self.held(source, destination))
            self.assertEqual(str(destination), raised.exception.filename)
            # Without the check, the same move replaces the destination.
            with mock.patch.object(platform_support, "RENAME_REPLACES", False):
                fsops.move(source, destination)
            self.assertFalse(source.exists())
            self.assertEqual("new\n", destination.read_text(encoding="utf-8"))

    def unavailable_rename(self, number: int) -> ctypes_bindings.NoReplaceRename:
        """A no-replace rename that fails with `number` and changes nothing, as one the file system refuses does."""
        _patch(self, mock.patch.object(ctypes_bindings, "errno_after", return_value=number))
        refused = mock.Mock(return_value=-1)
        return ctypes_bindings.NoReplaceRename(renamex_np=refused, renameat2=None)

    def test_a_no_replace_rename_the_file_system_cannot_make_falls_back_to_the_check_and_the_rename(self) -> None:
        for name in ("ENOSYS", "EINVAL", "ENOTSUP", "EOPNOTSUPP", "EPERM"):
            number = getattr(errno, name)
            with self.subTest(errno=name):
                self.root = Path(tempfile.mkdtemp(dir=self.root))
                renaming = self.unavailable_rename(number)
                _, source, destination = self.move_targets()[0]
                with mock.patch.object(ctypes_bindings, "no_replace_rename", return_value=renaming):
                    before = self.held(source, destination)
                    with self.assertRaises(FileExistsError):
                        fsops.move(source, destination)
                    self.assertEqual(before, self.held(source, destination))
                    fsops.move(source, self.root / "free.txt")
                self.assertEqual("new\n", (self.root / "free.txt").read_text(encoding="utf-8"))
                self.assertFalse(source.exists())

    def test_a_record_holding_no_no_replace_rename_falls_back_to_the_check_and_the_rename(self) -> None:
        # The record of a platform whose C library is loaded but names neither function, so nothing is called.
        neither = ctypes_bindings.NoReplaceRename(renamex_np=None, renameat2=None)
        _, source, destination = self.move_targets()[0]
        checked = mock.Mock(wraps=platform_support.refuse_existing_destination)
        with (
            mock.patch.object(ctypes_bindings, "no_replace_rename", return_value=neither),
            mock.patch.object(platform_support, "refuse_existing_destination", checked),
        ):
            before = self.held(source, destination)
            with self.assertRaises(FileExistsError) as raised:
                fsops.move(source, destination)
            self.assertEqual(str(destination), raised.exception.filename)
            self.assertEqual(before, self.held(source, destination))
            fsops.move(source, self.root / "free.txt")
        self.assertEqual([mock.call(destination), mock.call(self.root / "free.txt")], checked.call_args_list)
        self.assertEqual("new\n", (self.root / "free.txt").read_text(encoding="utf-8"))
        self.assertFalse(source.exists())

    def test_the_fallback_s_refusal_of_an_existing_destination_names_the_destination(self) -> None:
        # Windows' rename names the source first; a destination made after the fallback's check that the rename then
        # refuses is named as the check names one, on every platform.
        source, destination = self.root / "source", self.root / "destination"
        taken = FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(source))
        with (
            mock.patch.object(ctypes_bindings, "no_replace_rename", return_value=self.unavailable_rename(errno.ENOSYS)),
            mock.patch.object(platform_support, "refuse_existing_destination"),
            mock.patch.object(Path, "rename", side_effect=taken),
            self.assertRaises(FileExistsError) as raised,
        ):
            fsops.move(source, destination)
        self.assertEqual(
            (errno.EEXIST, os.strerror(errno.EEXIST), str(destination)),
            (raised.exception.errno, raised.exception.strerror, raised.exception.filename),
        )
        self.assertIsNone(raised.exception.__cause__)

    def refused_rename(self, refusals: int) -> list[Path]:
        """Make Path.rename, the rename Windows moves with, refuse its first `refusals` tries with WinError 5, as
        Windows does while another process holds the item or a file inside it open, then rename; returns the sources
        it was asked to rename, one for each try. No no-replace rename is available, as on Windows, and the rename
        refuses an existing destination itself, so nothing is checked before it."""
        real_rename = Path.rename
        tries: list[Path] = []

        def rename(path: Path, target: Path) -> Path:
            tries.append(path)
            if len(tries) <= refusals:
                raise PermissionError(errno.EACCES, "Access is denied", str(path), None, str(target))
            return real_rename(path, target)

        _patch(self, mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("none here")))
        _patch(self, mock.patch.object(platform_support, "RENAME_REPLACES", False))
        _patch(self, mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS))
        _patch(self, mock.patch.object(Path, "rename", rename))
        return tries

    def test_move_tries_its_rename_again_while_another_process_holds_the_item_open(self) -> None:
        tries = self.refused_rename(2)
        _, source, _ = self.move_targets()[1]
        fsops.move(source, self.root / "moved-skill")
        self.assertEqual([source] * 3, tries)
        self.assertFalse(source.exists())
        self.assertEqual("new-skill\n", (self.root / "moved-skill" / "SKILL.md").read_text(encoding="utf-8"))

    def test_move_raises_the_last_refusal_once_every_wait_is_spent_and_moves_nothing(self) -> None:
        tries = self.refused_rename(len(NO_WAITS) + 1)
        _, source, _ = self.move_targets()[1]
        before = self.held(source)
        with self.assertRaises(PermissionError) as raised:
            fsops.move(source, self.root / "moved-skill")
        # One try, and one more after each wait.
        self.assertEqual([source] * (len(NO_WAITS) + 1), tries)
        self.assertEqual(
            (str(source), str(self.root / "moved-skill")), (raised.exception.filename, raised.exception.filename2)
        )
        self.assertEqual(before, self.held(source))
        self.assertFalse((self.root / "moved-skill").exists())

    def fallback_for_a_folder(self) -> tuple[Path, Path]:
        """Force the fallback, with no no-replace rename, as a file system without the flag does, and give a folder to
        move and a free destination beside it."""
        _patch(self, mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("none here")))
        _patch(self, mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS))
        source = self.root / "new-skill"
        source.mkdir()
        (source / "SKILL.md").write_text("the run's copy\n", encoding="utf-8")
        return source, self.root / "moved-skill"

    def check_s_words(self) -> str:
        """The words platform_support's check before a rename refuses an existing destination in, read from its own
        error, never from the platform's table of error texts."""
        with (
            tempfile.TemporaryDirectory(prefix="deploy-fsops-check.") as existing,
            mock.patch.object(platform_support, "RENAME_REPLACES", True),
            self.assertRaises(FileExistsError) as check,
        ):
            platform_support.refuse_existing_destination(Path(existing))
        return str(check.exception.strerror)

    def another_program_at_the_rename(self, act: Callable[[Path], None]) -> list[Path]:
        """Make the platform's rename run `act` on the destination first, as another program writing there just before
        it, then rename; returns each source it was asked to rename."""
        real_rename = Path.rename
        tries: list[Path] = []

        def rename(path: Path, target: Path) -> Path:
            tries.append(path)
            if len(tries) == 1:
                act(target)
            return real_rename(path, target)

        _patch(self, mock.patch.object(Path, "rename", rename))
        return tries

    @unittest.skipIf(sys.platform == "win32", "Windows' rename reserves nothing")
    def test_a_folder_made_into_after_the_check_is_refused_and_both_are_kept(self) -> None:
        # Another program writes into the destination's name between the check and the rename. The fallback
        # holds the name with an empty folder of its own first, so the write lands inside it and the rename, which
        # replaces only an empty folder, refuses.
        source, destination = self.fallback_for_a_folder()

        def writes_inside(target: Path) -> None:
            target.mkdir(parents=True, exist_ok=True)  # as a program making its folder does: ours is already there
            (target / "theirs.txt").write_text("another program's file\n", encoding="utf-8")

        self.another_program_at_the_rename(writes_inside)
        with self.assertRaises(FileExistsError) as raised:
            fsops.move(source, destination)
        self.assertEqual((errno.EEXIST, str(destination)), (raised.exception.errno, raised.exception.filename))
        self.assertEqual("another program's file\n", (destination / "theirs.txt").read_text(encoding="utf-8"))
        self.assertEqual(["theirs.txt"], [path.name for path in destination.iterdir()])
        self.assertEqual("the run's copy\n", (source / "SKILL.md").read_text(encoding="utf-8"))

    @unittest.skipIf(sys.platform == "win32", "Windows' rename reserves nothing")
    def test_a_file_put_in_place_of_the_reserved_folder_is_refused_and_both_are_kept(self) -> None:
        source, destination = self.fallback_for_a_folder()

        def replaces_the_reservation(target: Path) -> None:
            target.rmdir()
            target.write_text("another program's file\n", encoding="utf-8")

        self.another_program_at_the_rename(replaces_the_reservation)
        with self.assertRaises(FileExistsError) as raised:
            fsops.move(source, destination)
        self.assertEqual((errno.EEXIST, str(destination)), (raised.exception.errno, raised.exception.filename))
        self.assertEqual("another program's file\n", destination.read_text(encoding="utf-8"))
        self.assertEqual("the run's copy\n", (source / "SKILL.md").read_text(encoding="utf-8"))

    @unittest.skipIf(sys.platform == "win32", "Windows' rename reserves nothing")
    def test_a_folder_destination_is_held_by_a_folder_of_the_moves_own_until_the_rename(self) -> None:
        source, destination = self.fallback_for_a_folder()
        seen: list[tuple[bool, list[str]]] = []
        made: list[BaseException] = []

        def another_program_makes_it(target: Path) -> None:
            seen.append((target.is_dir(), [path.name for path in target.iterdir()]))
            try:
                target.mkdir()
            except FileExistsError as refused:
                made.append(refused)

        tries = self.another_program_at_the_rename(another_program_makes_it)
        checked = mock.Mock(wraps=platform_support.refuse_existing_destination)
        with mock.patch.object(platform_support, "refuse_existing_destination", checked):
            fsops.move(source, destination)
        self.assertEqual([(True, [])], seen)
        self.assertEqual(1, len(made))
        self.assertEqual([source], tries)
        checked.assert_not_called()
        self.assertFalse(source.exists())
        self.assertEqual("the run's copy\n", (destination / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_destination_the_platform_s_rename_refuses_is_refused_in_the_check_s_words(self) -> None:
        # The path every move takes on Windows: no no-replace rename, no reservation and no check, since
        # RENAME_REPLACES is False there, and the platform's own rename refusing an existing destination in its own
        # words. The move refuses it in the words the check before a rename gives, which the dry run's preview of a
        # recovery gives too, so the two agree. Driven on every platform, for each shape a move meets.
        _patch(self, mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("none here")))
        _patch(self, mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS))
        real_rename = Path.rename

        def rename(path: Path, target: Path) -> Path:
            if os.path.lexists(target):
                raise FileExistsError(errno.EEXIST, "Cannot create a file when that file already exists", str(path))
            return real_rename(path, target)

        for shape, source, destination in self.move_targets():
            with (
                self.subTest(shape),
                mock.patch.object(platform_support, "RENAME_REPLACES", False),
                mock.patch.object(Path, "rename", rename),
            ):
                before = self.held(source, destination)
                with self.assertRaises(FileExistsError) as raised:
                    fsops.move(source, destination)
                self.assertEqual(before, self.held(source, destination))
                self.assertEqual(
                    (errno.EEXIST, self.check_s_words(), str(destination)),
                    (raised.exception.errno, raised.exception.strerror, raised.exception.filename),
                )

    def test_a_reservation_refused_in_the_platform_s_own_words_is_refused_in_the_check_s_words(self) -> None:
        # An existing destination refuses the reservation, whose folder the platform makes, in the platform's words;
        # the move refuses it in the check's, as its other refusals of an existing destination do.
        source, destination = self.fallback_for_a_folder()
        windows = FileExistsError(errno.EEXIST, "Cannot create a file when that file already exists", str(destination))
        with (
            mock.patch.object(platform_support, "RENAME_REPLACES", True),
            mock.patch.object(fsops, "reserve_folder", side_effect=windows),
            self.assertRaises(FileExistsError) as raised,
        ):
            fsops.move(source, destination)
        self.assertEqual(
            (errno.EEXIST, self.check_s_words(), str(destination)),
            (raised.exception.errno, raised.exception.strerror, raised.exception.filename),
        )

    def test_a_folder_destination_already_there_is_refused_naming_it(self) -> None:
        for shape in ("empty folder", "folder", "file", "link to nothing"):
            with self.subTest(shape):
                self.root = Path(tempfile.mkdtemp(dir=self.root))
                source, destination = self.fallback_for_a_folder()
                if shape == "empty folder":
                    destination.mkdir()
                elif shape == "folder":
                    destination.mkdir()
                    (destination / "SKILL.md").write_text("old\n", encoding="utf-8")
                elif shape == "file":
                    destination.write_text("old\n", encoding="utf-8")
                elif platform_support.WINDOWS:
                    continue
                else:
                    destination.symlink_to(self.root / "nowhere")
                before = sorted(path.name for path in self.root.iterdir())
                with (
                    mock.patch.object(platform_support, "RENAME_REPLACES", True),
                    self.assertRaises(FileExistsError) as raised,
                ):
                    fsops.move(source, destination)
                self.assertEqual(
                    (errno.EEXIST, self.check_s_words(), str(destination)),
                    (raised.exception.errno, raised.exception.strerror, raised.exception.filename),
                )
                self.assertEqual(before, sorted(path.name for path in self.root.iterdir()))
                self.assertEqual("the run's copy\n", (source / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_missing_source_folder_is_named_with_its_destination_and_nothing_is_reserved(self) -> None:
        _, destination = self.fallback_for_a_folder()
        missing = self.root / "gone"
        with (
            mock.patch.object(platform_support, "RENAME_REPLACES", True),
            self.assertRaises(FileNotFoundError) as raised,
        ):
            fsops.move(missing, destination)
        self.assertEqual((str(missing), str(destination)), (raised.exception.filename, raised.exception.filename2))
        self.assertFalse(os.path.lexists(destination))

    @unittest.skipIf(sys.platform == "win32", "Windows' rename reserves nothing")
    def test_a_file_system_that_cannot_rename_onto_an_empty_folder_falls_back_to_the_check_and_the_rename(self) -> None:
        # SMB, WSL's drvfs, and some FUSE file systems refuse to rename a folder onto an empty one. The reservation is
        # removed and the move makes the check and the rename it made before, once.
        source, destination = self.fallback_for_a_folder()
        real_rename = Path.rename
        tries: list[bool] = []

        def rename(path: Path, target: Path) -> Path:
            tries.append(target.exists())
            if target.exists():
                raise OSError(errno.EEXIST, os.strerror(errno.EEXIST), str(path), None, str(target))
            return real_rename(path, target)

        checked = mock.Mock(wraps=platform_support.refuse_existing_destination)
        with (
            mock.patch.object(Path, "rename", rename),
            mock.patch.object(platform_support, "refuse_existing_destination", checked),
        ):
            fsops.move(source, destination)
        self.assertEqual([True, False], tries)
        self.assertEqual([mock.call(destination)], checked.call_args_list)
        self.assertFalse(source.exists())
        self.assertEqual("the run's copy\n", (destination / "SKILL.md").read_text(encoding="utf-8"))

    @unittest.skipIf(sys.platform == "win32", "Windows' rename reserves nothing")
    def test_a_refused_rename_onto_the_reservation_is_tried_again_inside_the_one_reservation(self) -> None:
        source, destination = self.fallback_for_a_folder()
        real_rename = Path.rename
        tries: list[Path] = []

        def rename(path: Path, target: Path) -> Path:
            tries.append(path)
            if len(tries) <= 2:
                raise PermissionError(errno.EACCES, "Access is denied", str(path), None, str(target))
            return real_rename(path, target)

        reserved = mock.Mock(wraps=fsops.reserve_folder)
        with mock.patch.object(Path, "rename", rename), mock.patch.object(fsops, "reserve_folder", reserved):
            fsops.move(source, destination)
        self.assertEqual([mock.call(destination)], reserved.call_args_list)
        self.assertEqual([source] * 3, tries)
        self.assertEqual("the run's copy\n", (destination / "SKILL.md").read_text(encoding="utf-8"))

    @unittest.skipIf(sys.platform == "win32", "Windows' rename reserves nothing")
    def test_a_refusal_whose_reservation_cannot_be_removed_is_raised_at_once_and_never_tried_again(self) -> None:
        source, destination = self.fallback_for_a_folder()
        refusal = PermissionError(errno.EACCES, "Access is denied", str(source), None, str(destination))
        rename = mock.Mock(side_effect=refusal)
        kept = OSError(errno.EBUSY, "Device or resource busy", str(destination))
        with (
            mock.patch.object(Path, "rename", rename),
            mock.patch.object(fsops, "remove_empty_folder", side_effect=kept),
            self.assertRaises(PermissionError) as raised,
        ):
            fsops.move(source, destination)
        self.assertIs(refusal, raised.exception)
        # The tries inside the one reservation, and no fallback after its removal failed.
        self.assertEqual(len(NO_WAITS) + 1, rename.call_count)
        self.assertEqual("the run's copy\n", (source / "SKILL.md").read_text(encoding="utf-8"))

    @unittest.skipIf(sys.platform == "win32", "Windows' rename reserves nothing")
    def test_a_refusal_throughout_removes_the_reservation_and_falls_back_once(self) -> None:
        source, destination = self.fallback_for_a_folder()
        refusal = PermissionError(errno.EACCES, "Access is denied", str(source), None, str(destination))
        rename = mock.Mock(side_effect=refusal)
        with mock.patch.object(Path, "rename", rename), self.assertRaises(PermissionError) as raised:
            fsops.move(source, destination)
        self.assertIs(refusal, raised.exception)
        # The tries onto the reservation, then the fallback's tries once it was removed.
        self.assertEqual(2 * (len(NO_WAITS) + 1), rename.call_count)
        self.assertFalse(os.path.lexists(destination))
        self.assertEqual("the run's copy\n", (source / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_rename_refused_as_another_entry_took_the_reservation_is_raised_naming_the_destination(self) -> None:
        # Each errno a rename onto the reservation gives once another entry took its place, a reservation that cannot
        # then be removed: the refusal names the destination, as the check does, never the rename's own error.
        for number in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOTDIR, errno.EISDIR):
            with self.subTest(errno.errorcode[number]):
                self.root = Path(tempfile.mkdtemp(dir=self.root))
                source, destination = self.fallback_for_a_folder()
                taken = OSError(number, "taken", str(source), None, str(destination))
                with (
                    mock.patch.object(platform_support, "RENAME_REPLACES", True),
                    mock.patch.object(Path, "rename", side_effect=taken),
                    mock.patch.object(fsops, "remove_empty_folder", side_effect=OSError(errno.ENOTEMPTY, "kept")),
                    self.assertRaises(FileExistsError) as raised,
                ):
                    fsops.move(source, destination)
                self.assertIsNot(taken, raised.exception)
                self.assertEqual(
                    (errno.EEXIST, self.check_s_words(), str(destination), None),
                    (
                        raised.exception.errno,
                        raised.exception.strerror,
                        raised.exception.filename,
                        raised.exception.filename2,
                    ),
                )
                self.assertEqual("the run's copy\n", (source / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_reservation_that_cannot_be_made_leaves_the_fallback_to_move_or_raise_as_before(self) -> None:
        # A missing parent: the fallback's check and rename raise what they raised before reserving, naming the source
        # and the destination.
        source, _ = self.fallback_for_a_folder()
        destination = self.root / "missing" / "moved-skill"
        failures: list[tuple[type[OSError], object, object]] = []
        for replaces in (False, True):
            with (
                mock.patch.object(platform_support, "RENAME_REPLACES", replaces),
                self.assertRaises(OSError) as raised,
            ):
                fsops.move(source, destination)
            failures.append((type(raised.exception), raised.exception.filename, raised.exception.filename2))
        self.assertEqual([(FileNotFoundError, str(source), str(destination))] * 2, failures)
        # A reservation refused for another reason: the fallback moves the folder.
        refused = PermissionError(errno.EACCES, "Access is denied", str(self.root / "moved-skill"))
        with (
            mock.patch.object(platform_support, "RENAME_REPLACES", True),
            mock.patch.object(fsops, "reserve_folder", side_effect=refused),
        ):
            fsops.move(source, self.root / "moved-skill")
        self.assertFalse(source.exists())
        self.assertEqual("the run's copy\n", (self.root / "moved-skill" / "SKILL.md").read_text(encoding="utf-8"))

    def test_an_empty_folder_whose_removal_is_refused_is_removed_once_the_refusal_passes(self) -> None:
        _patch(self, mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS))
        folder = self.root / "reserved"
        folder.mkdir()
        real_rmdir = Path.rmdir
        tries: list[Path] = []

        def rmdir(path: Path) -> None:
            tries.append(path)
            if len(tries) == 1:
                raise PermissionError(errno.EACCES, "Access is denied", str(path))
            real_rmdir(path)

        with mock.patch.object(Path, "rmdir", rmdir):
            fsops.remove_empty_folder(folder)
        self.assertEqual([folder, folder], tries)
        self.assertFalse(os.path.lexists(folder))

    def test_a_file_source_is_never_reserved_for(self) -> None:
        _patch(self, mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("none here")))
        source = self.root / "agent.md"
        source.write_text("agent\n", encoding="utf-8")
        reserved = mock.Mock(wraps=fsops.reserve_folder)
        with (
            mock.patch.object(platform_support, "RENAME_REPLACES", True),
            mock.patch.object(fsops, "reserve_folder", reserved),
        ):
            fsops.move(source, self.root / "moved.md")
        reserved.assert_not_called()
        self.assertEqual("agent\n", (self.root / "moved.md").read_text(encoding="utf-8"))

    def test_each_try_of_the_fallback_checks_again_before_its_rename(self) -> None:
        # Where the rename replaces, as a POSIX rename does and Path.replace stands for here, a destination another
        # program makes while the move waits between tries is refused by the next try's check, never replaced: the
        # wait never widens the window between a check and its rename.
        source, destination = self.root / "source.txt", self.root / "destination.txt"
        source.write_text("the run's copy\n", encoding="utf-8")
        tries: list[Path] = []

        def rename(path: Path, target: Path) -> Path:
            tries.append(path)
            if len(tries) == 1:
                target.write_text("another program's file\n", encoding="utf-8")
                raise PermissionError(errno.EACCES, "Access is denied", str(path), None, str(target))
            return path.replace(target)

        checked = mock.Mock(wraps=platform_support.refuse_existing_destination)
        with (
            mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("none here")),
            mock.patch.object(platform_support, "RENAME_REPLACES", True),
            mock.patch.object(platform_support, "refuse_existing_destination", checked),
            mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS),
            mock.patch.object(Path, "rename", rename),
            self.assertRaises(FileExistsError) as raised,
        ):
            fsops.move(source, destination)
        self.assertEqual(str(destination), raised.exception.filename)
        self.assertEqual([source], tries)
        self.assertEqual([mock.call(destination)] * 2, checked.call_args_list)
        self.assertEqual("another program's file\n", destination.read_text(encoding="utf-8"))
        self.assertEqual("the run's copy\n", source.read_text(encoding="utf-8"))

    def test_move_raises_a_failure_other_than_a_refusal_at_once(self) -> None:
        tries = self.refused_rename(0)
        with self.assertRaises(FileNotFoundError):
            fsops.move(self.root / "nothing", self.root / "moved")
        self.assertEqual([self.root / "nothing"], tries)

    def test_the_no_replace_rename_is_tried_again_while_it_is_refused(self) -> None:
        _patch(self, mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS))
        _patch(self, mock.patch.object(ctypes_bindings, "errno_after", return_value=errno.EACCES))
        refused_twice = mock.Mock(side_effect=[-1, -1, 0])
        renaming = ctypes_bindings.NoReplaceRename(renamex_np=refused_twice, renameat2=None)
        with mock.patch.object(ctypes_bindings, "no_replace_rename", return_value=renaming):
            fsops.move(self.root / "source", self.root / "destination")
        self.assertEqual(3, refused_twice.call_count)

    def test_a_no_replace_rename_s_other_failure_is_raised_as_os_rename_raises_it(self) -> None:
        with (
            mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS),
            mock.patch.object(ctypes_bindings, "no_replace_rename", return_value=self.unavailable_rename(errno.EACCES)),
            self.assertRaises(PermissionError) as raised,
        ):
            fsops.move(self.root / "source", self.root / "destination")
        self.assertEqual(
            (errno.EACCES, os.strerror(errno.EACCES), str(self.root / "source"), str(self.root / "destination")),
            (raised.exception.errno, raised.exception.strerror, raised.exception.filename, raised.exception.filename2),
        )

    def test_a_no_replace_rename_that_fails_without_an_errno_is_never_taken_for_a_rename(self) -> None:
        with (
            mock.patch.object(ctypes_bindings, "no_replace_rename", return_value=self.unavailable_rename(0)),
            self.assertRaises(OSError) as raised,
        ):
            fsops.move(self.root / "source", self.root / "destination")
        self.assertEqual(
            (errno.EIO, os.strerror(errno.EIO), str(self.root / "source"), str(self.root / "destination")),
            (raised.exception.errno, raised.exception.strerror, raised.exception.filename, raised.exception.filename2),
        )

    def test_a_move_onto_the_source_s_own_entry_is_refused_before_the_no_replace_rename(self) -> None:
        # renamex_np with RENAME_EXCL lets a move onto the source's own entry through, which main's check refused, so
        # the move refuses it first; the hard link stands for every name that reaches the same entry, a case-only
        # variant on a case-insensitive volume among them.
        source = self.root / "new.txt"
        source.write_text("new\n", encoding="utf-8")
        os.link(source, self.root / "linked.txt")
        renamed = mock.Mock(return_value=0)
        renaming = ctypes_bindings.NoReplaceRename(renamex_np=renamed, renameat2=None)
        for destination in (source, self.root / "linked.txt"):
            with (
                self.subTest(destination=destination.name),
                mock.patch.object(ctypes_bindings, "no_replace_rename", return_value=renaming),
                self.assertRaises(FileExistsError) as raised,
            ):
                fsops.move(source, destination)
            self.assertEqual(
                (errno.EEXIST, os.strerror(errno.EEXIST), str(destination)),
                (raised.exception.errno, raised.exception.strerror, raised.exception.filename),
            )
        renamed.assert_not_called()
        self.assertEqual(["linked.txt", "new.txt"], sorted(path.name for path in self.root.iterdir()))

    @unittest.skipIf(sys.platform == "win32", "Windows' own rename lets a case-only rename through, as it did")
    def test_macos_and_linux_refuse_a_move_onto_the_source_s_own_entry_as_the_check_did(self) -> None:
        file, folder = self.root / "Name.txt", self.root / "Folder"
        file.write_text("new\n", encoding="utf-8")
        folder.mkdir()
        for source in (file, folder):
            variant = source.with_name(source.name.lower())
            with self.subTest(source=source.name), self.assertRaises(FileExistsError):
                fsops.move(source, source)
            # The volume decides whether the case-only name is the source's own entry: on a case-insensitive one
            # the move is refused, and on a case-sensitive one the name is free and the move renames.
            own = os.path.lexists(variant) and os.path.samestat(os.lstat(source), os.lstat(variant))
            with self.subTest(source=source.name, own=own):
                if own:
                    with self.assertRaises(FileExistsError):
                        fsops.move(source, variant)
                    self.assertIn(source.name, [path.name for path in self.root.iterdir()])
                else:
                    fsops.move(source, variant)
                    self.assertIn(variant.name, [path.name for path in self.root.iterdir()])

    def test_each_no_replace_rename_is_called_with_its_flag_and_the_paths_as_bytes(self) -> None:
        # The flags pinned as the C libraries' literals: RENAME_EXCL is 4, RENAME_NOREPLACE 1, and AT_FDCWD -100.
        source, destination = self.root / "source", self.root / "destination"
        encoded = (os.fsencode(source), os.fsencode(destination))
        for renaming, expected in (
            (ctypes_bindings.NoReplaceRename(renamex_np=mock.Mock(return_value=0), renameat2=None), (*encoded, 4)),
            (
                ctypes_bindings.NoReplaceRename(renamex_np=None, renameat2=mock.Mock(return_value=0)),
                (-100, encoded[0], -100, encoded[1], 1),
            ),
        ):
            called = renaming.renamex_np or renaming.renameat2
            with (
                self.subTest(expected=expected),
                mock.patch.object(ctypes_bindings, "no_replace_rename", return_value=renaming),
            ):
                fsops.move(source, destination)
            assert isinstance(called, mock.Mock)
            called.assert_called_once_with(*expected)

    def test_each_no_replace_rename_s_refusal_reads_the_errno_its_own_call_set(self) -> None:
        # errno_after answers only for the call that failed, so a refusal read from any other call, or never read, is
        # seen: the existing destination is refused naming it, on every platform, for each library's rename.
        source, destination = self.root / "source", self.root / "destination"
        for name, renaming in (
            ("renamex_np", ctypes_bindings.NoReplaceRename(renamex_np=mock.Mock(return_value=-1), renameat2=None)),
            ("renameat2", ctypes_bindings.NoReplaceRename(renamex_np=None, renameat2=mock.Mock(return_value=-1))),
        ):

            def errno_after(call: str, name: str = name) -> int:
                if call != name:
                    raise AssertionError(f"the errno of {call} was read after {name} failed")
                return errno.EEXIST

            with (
                self.subTest(name),
                mock.patch.object(ctypes_bindings, "no_replace_rename", return_value=renaming),
                mock.patch.object(ctypes_bindings, "errno_after", side_effect=errno_after),
                self.assertRaises(FileExistsError) as raised,
            ):
                fsops.move(source, destination)
            self.assertEqual(
                (errno.EEXIST, os.strerror(errno.EEXIST), str(destination)),
                (raised.exception.errno, raised.exception.strerror, raised.exception.filename),
            )

    def test_a_move_raises_the_audit_event_os_rename_raises(self) -> None:
        (self.root / "new.txt").write_text("new\n", encoding="utf-8")
        source, destination = self.root / "new.txt", self.root / "moved.txt"
        RECORDED.clear()
        RECORDING.append(True)
        try:
            fsops.move(source, destination)
        finally:
            RECORDING.clear()
        # The event is raised by fsops where the no-replace rename runs and by os.rename where Windows' own rename does,
        # which passes the paths on as strings, so each is compared as the path it names.
        recorded = [
            (event, tuple(os.fspath(value) if isinstance(value, (str, os.PathLike)) else value for value in arguments))
            for event, arguments in RECORDED
        ]
        self.assertIn(("os.rename", (os.fspath(source), os.fspath(destination), -1, -1)), recorded)

    def test_a_path_holding_a_nul_is_refused_before_any_rename(self) -> None:
        (self.root / "new.txt").write_text("new\n", encoding="utf-8")
        for source, destination in (
            (self.root / "new.txt", self.root / "moved\0.txt"),
            (self.root / "new\0.txt", self.root / "moved.txt"),
        ):
            with self.subTest(source=str(source)), self.assertRaises(ValueError):
                fsops.move(source, destination)
        self.assertEqual(["new.txt"], sorted(path.name for path in self.root.iterdir()))

    def test_a_path_holding_a_nul_is_refused_as_os_rename_refuses_it_where_no_no_replace_rename_is_available(
        self,
    ) -> None:
        (self.root / "new.txt").write_text("new\n", encoding="utf-8")
        with mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("no such rename here")):
            for source, destination in (
                (self.root / "new.txt", self.root / "moved\0.txt"),
                (self.root / "new\0.txt", self.root / "moved.txt"),
            ):
                with self.subTest(source=str(source)), self.assertRaises(ValueError):
                    fsops.move(source, destination)
        self.assertEqual(["new.txt"], sorted(path.name for path in self.root.iterdir()))

    @unittest.skipIf(sys.platform == "win32", "Windows' own rename refuses an existing destination")
    def test_macos_and_linux_rename_through_the_no_replace_rename_never_the_fallback(self) -> None:
        # A leg whose C library or file system lost the primitive would pass the other move tests through the
        # fallback's check; here the fallback fails the test instead. So it fails by design, and is no flake, on any
        # machine whose temporary folder or C library lacks the primitive: an exFAT, NFS, or WSL drvfs folder, musl
        # or a glibc before 2.28, or a sandbox that refuses the call with EPERM.
        fallback = AssertionError("the move took the fallback")
        (self.root / "new.txt").write_text("new\n", encoding="utf-8")
        (self.root / "taken.txt").write_text("taken\n", encoding="utf-8")
        with (
            mock.patch.object(platform_support, "refuse_existing_destination", side_effect=fallback),
            mock.patch.object(Path, "rename", side_effect=fallback),
        ):
            with self.assertRaises(FileExistsError) as raised:
                fsops.move(self.root / "new.txt", self.root / "taken.txt")
            self.assertEqual(str(self.root / "taken.txt"), raised.exception.filename)
            fsops.move(self.root / "new.txt", self.root / "moved.txt")
        self.assertEqual("new\n", (self.root / "moved.txt").read_text(encoding="utf-8"))
        self.assertEqual("taken\n", (self.root / "taken.txt").read_text(encoding="utf-8"))

    def test_remove_deletes_a_read_only_file(self) -> None:
        path = self.read_only(self.root / "held.txt", "read-only\n")
        fsops.remove(path)
        self.assertFalse(path.exists())

    def test_remove_deletes_a_tree_holding_a_read_only_file(self) -> None:
        tree = self.root / "skill"
        self.read_only(tree / "scripts" / "pack.idx", "read-only\n")
        (tree / "SKILL.md").write_text("writable\n", encoding="utf-8")
        fsops.remove(tree)
        self.assertFalse(tree.exists())

    def test_remove_file_deletes_a_read_only_file(self) -> None:
        path = self.read_only(self.root / "held.txt", "read-only\n")
        fsops.remove_file(path)
        self.assertFalse(path.exists())

    def test_remove_file_makes_a_read_only_file_whose_unlink_is_refused_writable_and_deletes_it(self) -> None:
        # Windows refuses to unlink a read-only file; the refusal is injected so every platform reaches the retry.
        path = self.read_only(self.root / "held.txt", "read-only\n")
        refused = PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
        with (
            mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS),
            mock.patch.object(Path, "unlink", side_effect=refused) as unlink,
        ):
            fsops.remove_file(path)
        self.assertFalse(os.path.lexists(path))
        unlink.assert_called_once_with()

    def test_remove_file_refuses_a_folder_and_leaves_it_in_place(self) -> None:
        folder = self.root / "empty"
        folder.mkdir()
        with mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS), self.assertRaises(OSError):
            fsops.remove_file(folder)
        self.assertTrue(folder.is_dir())

    def test_remove_unlinks_a_link_and_never_follows_it_into_its_target(self) -> None:
        target = self.root / "target"
        (target / "SKILL.md").parent.mkdir(parents=True)
        (target / "SKILL.md").write_text("kept\n", encoding="utf-8")
        link = self.root / "link"
        make_directory_link(link, target)
        fsops.remove(link)
        self.assertFalse(os.path.lexists(link))
        self.assertEqual("kept\n", (target / "SKILL.md").read_text(encoding="utf-8"))

    def test_remove_refuses_a_path_whose_metadata_cannot_be_read_and_deletes_nothing(self) -> None:
        tree = self.root / "skill"
        (tree / "SKILL.md").parent.mkdir(parents=True)
        (tree / "SKILL.md").write_text("kept\n", encoding="utf-8")
        real = os.lstat
        for failure in (
            PermissionError(errno.EACCES, "Access is denied"),
            OSError(errno.ELOOP, "Too many levels of symbolic links"),
        ):

            def lstat(target: Any, *rest: Any, failure: OSError = failure, **options: Any) -> os.stat_result:
                if os.fspath(target) == os.fspath(tree):
                    raise failure
                return real(target, *rest, **options)

            with (
                self.subTest(failure=failure),
                mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS),
                mock.patch.object(os, "lstat", side_effect=lstat),
                mock.patch.object(tree_removal, "remove_tree") as removed_tree,
                self.assertRaises(OSError) as raised,
            ):
                fsops.remove(tree)
            self.assertIs(failure, raised.exception)
            removed_tree.assert_not_called()
            self.assertEqual("kept\n", (tree / "SKILL.md").read_text(encoding="utf-8"))

    def test_remove_raises_a_folder_it_cannot_list_as_a_permission_error_and_touches_nothing_outside(self) -> None:
        # A folder in the tree that refuses its listing, as one the user locked does: rmtree opens it (os.open, its
        # descriptor-based walk on macOS and Linux) or lists it (os.scandir, its walk on Windows). The refusal is raised
        # as the PermissionError it is, an OSError every caller of remove handles, never retried by calling the listing
        # again, which raised a TypeError there before.
        tree, neighbour = self.tree_beside_a_neighbour()
        (tree / "locked").mkdir()
        (tree / "locked" / "kept.txt").write_text("locked\n", encoding="utf-8")
        real_open, real_scandir = os.open, os.scandir

        def refused(path: object) -> bool:
            return isinstance(path, (str, os.PathLike)) and Path(os.fspath(path)).name == "locked"

        # Each stand-in takes the arguments the real call takes, flags required, so a call the real one refuses fails.
        def opening(path: Any, flags: int, *rest: Any, **options: Any) -> int:
            if refused(path):
                raise PermissionError(errno.EACCES, "Permission denied", os.fspath(path))
            return real_open(path, flags, *rest, **options)

        def listing(path: Any = ".") -> Any:
            if refused(path):
                raise PermissionError(errno.EACCES, "Permission denied", os.fspath(path))
            return real_scandir(path)

        before = self.held(neighbour)
        with (
            mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS),
            mock.patch("os.open", side_effect=opening),
            mock.patch("os.scandir", side_effect=listing),
            self.assertRaises(PermissionError) as raised,
        ):
            fsops.remove(tree)
        self.assertIsInstance(raised.exception, OSError)
        self.assertEqual("locked", Path(os.fspath(raised.exception.filename)).name)
        self.assertEqual("locked\n", (tree / "locked" / "kept.txt").read_text(encoding="utf-8"))
        self.assertEqual(before, self.held(neighbour))

    def test_remove_still_raises_what_clearing_read_only_cannot_fix(self) -> None:
        tree = self.root / "skill"
        (tree / "scripts").mkdir(parents=True)
        (tree / "scripts" / "run.py").write_text("print()\n", encoding="utf-8")
        failure = OSError(16, "Device or resource busy", str(tree / "scripts" / "run.py"))
        with mock.patch("os.unlink", side_effect=failure), self.assertRaises(OSError) as raised:
            fsops.remove(tree)
        self.assertIs(failure, raised.exception)

    def test_remove_never_changes_what_a_link_it_cannot_delete_leads_to(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        tree = self.root / "skill"
        tree.mkdir()
        make_directory_link(tree / "link", outside)
        outside.chmod(0o444)
        self.addCleanup(outside.chmod, 0o755)
        before = stat.S_IMODE(outside.stat().st_mode)
        self.held_open("link", None)
        with self.assertRaises(PermissionError):
            fsops.remove(tree)
        self.assertEqual(before, stat.S_IMODE(outside.stat().st_mode))

    def held_open(self, name: str, refusals: int | None) -> list[str]:
        """Make os.unlink refuse to delete a file called `name` with WinError 5, as Windows does while another process
        holds it open without delete sharing: its first `refusals` calls, or every call when None, then delete it.
        Returns the name of each call, made by the tree's removal and by the read-only retry alike; no wait sleeps."""
        real_unlink = os.unlink
        calls: list[str] = []

        def unlink(path: Any, *rest: Any, **options: Any) -> None:
            if Path(os.fspath(path)).name == name:
                calls.append(name)
                if refusals is None or len(calls) <= refusals:
                    raise PermissionError(errno.EACCES, "Access is denied", os.fspath(path))
            real_unlink(path, *rest, **options)

        _patch(self, mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS))
        _patch(self, mock.patch("os.unlink", side_effect=unlink))
        return calls

    def tree_beside_a_neighbour(self) -> tuple[Path, Path]:
        """A tree whose removal deletes one file before it meets `held.txt`, and a neighbour of the same name prefix
        outside it, which a removal tried again must never reach."""
        tree = self.root / "skill"
        (tree / "a").mkdir(parents=True)
        (tree / "a" / "first.txt").write_text("first\n", encoding="utf-8")
        (tree / "z").mkdir()
        (tree / "z" / "held.txt").write_text("held\n", encoding="utf-8")
        neighbour = self.root / "skill-neighbour"
        neighbour.mkdir()
        (neighbour / "held.txt").write_text("kept\n", encoding="utf-8")
        return tree, neighbour

    def test_remove_tries_again_while_another_process_holds_a_file_in_the_tree_open(self) -> None:
        tree, neighbour = self.tree_beside_a_neighbour()
        # Each try asks twice: the tree's removal, then the read-only retry after its chmod. Two tries are refused.
        calls = self.held_open("held.txt", 4)
        fsops.remove(tree)
        self.assertEqual(5, len(calls))
        self.assertFalse(os.path.lexists(tree))
        self.assertEqual("kept\n", (neighbour / "held.txt").read_text(encoding="utf-8"))

    def test_remove_tries_a_file_again_while_another_process_holds_it_open(self) -> None:
        path = self.root / "held.txt"
        path.write_text("held\n", encoding="utf-8")
        calls = self.held_open("held.txt", 2)
        fsops.remove(path)
        self.assertEqual(3, len(calls))
        self.assertFalse(os.path.lexists(path))

    def test_remove_raises_the_last_refusal_once_every_wait_is_spent_and_touches_nothing_outside_the_tree(self) -> None:
        tree, neighbour = self.tree_beside_a_neighbour()
        calls = self.held_open("held.txt", None)
        with self.assertRaises(PermissionError) as raised:
            fsops.remove(tree)
        # One try, and one more after each wait, each asking twice.
        self.assertEqual(2 * (len(NO_WAITS) + 1), len(calls))
        # The refusal names the held file, or, where rmtree's descriptor-based walk renames it, the folder holding it.
        self.assertIn(Path(os.fspath(raised.exception.filename)).name, ("held.txt", "z"))
        # The held file stays, and nothing outside the tree changes. Which of the tree's other entries a refused try
        # deleted first is left open: it follows the order the folder lists in and rmtree's walk, which differ between
        # the descriptor-based walk of macOS and Linux and the walk of Windows, which removes a folder only after all
        # of its siblings' contents.
        self.assertEqual("held\n", (tree / "z" / "held.txt").read_text(encoding="utf-8"))
        self.assertEqual("kept\n", (neighbour / "held.txt").read_text(encoding="utf-8"))

    def test_remove_raises_a_failure_other_than_a_refusal_at_once(self) -> None:
        path = self.root / "gone.txt"
        path.write_text("gone\n", encoding="utf-8")
        failure = FileNotFoundError(errno.ENOENT, "No such file or directory", str(path))
        unlink = mock.Mock(side_effect=failure)
        with (
            mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS),
            mock.patch("os.unlink", unlink),
            self.assertRaises(FileNotFoundError) as raised,
        ):
            fsops.remove(path)
        self.assertIs(failure, raised.exception)
        self.assertEqual(1, unlink.call_count)

    def test_write_atomic_removes_its_temporary_file_when_the_replace_is_refused_after_every_wait(self) -> None:
        target = self.root / "info.json"
        target.write_text("previous\n", encoding="utf-8")
        replace = mock.Mock(side_effect=PermissionError(5, "Access is denied"))
        with (
            mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS),
            mock.patch.object(Path, "replace", replace),
            self.assertRaises(PermissionError),
        ):
            fsops.write_atomic(target, b"next\n")
        # One try, and one more after each wait.
        self.assertEqual(len(NO_WAITS) + 1, replace.call_count)
        self.assertEqual(["info.json"], sorted(path.name for path in self.root.iterdir()))
        self.assertEqual("previous\n", target.read_text(encoding="utf-8"))

    def test_write_atomic_tries_its_replace_again_while_a_reader_holds_the_target(self) -> None:
        # Windows refuses to replace a file another process holds open, as a reader of the manifest does, with WinError
        # 5, which Python raises as PermissionError; the replace succeeds once the reader closes it.
        target = self.root / ".deploy-manifest.json"
        target.write_text("previous\n", encoding="utf-8")
        real_replace = Path.replace
        tries: list[str] = []

        def replace(path: Path, destination: Path) -> Path:
            tries.append(path.name)
            if len(tries) <= 2:
                raise PermissionError(5, "Access is denied", str(destination))
            return real_replace(path, destination)

        with mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS), mock.patch.object(Path, "replace", replace):
            fsops.write_atomic(target, b"next\n")
        self.assertEqual(3, len(tries))
        self.assertEqual(1, len(set(tries)))
        self.assertEqual("next\n", target.read_text(encoding="utf-8"))
        self.assertEqual([".deploy-manifest.json"], sorted(path.name for path in self.root.iterdir()))

    def test_write_atomic_runs_a_check_before_every_try_and_keeps_a_save_made_during_a_wait(self) -> None:
        class Changed(Exception):
            pass

        target = self.root / "skills.config"
        target.write_text("previous\n", encoding="utf-8")
        staged: list[int] = []

        def check() -> None:
            staged.append(len(list(self.root.iterdir())))
            if target.read_text(encoding="utf-8") != "previous\n":
                raise Changed

        def wait(_seconds: float) -> None:
            target.write_text("saved\n", encoding="utf-8")

        replace = mock.Mock(side_effect=PermissionError(5, "Access is denied"))
        with (
            mock.patch.object(Path, "replace", replace),
            mock.patch("time.sleep", wait),
            self.assertRaises(Changed),
        ):
            fsops.write_atomic(target, b"next\n", check=check)
        self.assertEqual((1, [2, 2]), (replace.call_count, staged), "each check runs with the copy already written")
        self.assertEqual("saved\n", target.read_text(encoding="utf-8"))
        self.assertEqual(["skills.config"], sorted(path.name for path in self.root.iterdir()))

    def test_write_atomic_raises_a_replace_failure_other_than_a_refusal_at_once(self) -> None:
        target = self.root / "info.json"
        target.write_text("previous\n", encoding="utf-8")
        failure = OSError(errno.EIO, "Input/output error")
        replace = mock.Mock(side_effect=failure)
        with (
            mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS),
            mock.patch.object(Path, "replace", replace),
            self.assertRaises(OSError) as raised,
        ):
            fsops.write_atomic(target, b"next\n")
        self.assertIs(failure, raised.exception)
        self.assertEqual(1, replace.call_count)
        self.assertEqual(["info.json"], sorted(path.name for path in self.root.iterdir()))
        self.assertEqual("previous\n", target.read_text(encoding="utf-8"))

    def test_write_atomic_removes_its_temporary_file_when_the_write_fails(self) -> None:
        target = self.root / "token"
        with mock.patch("os.fsync", side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError):
            fsops.write_atomic(target, b"token")
        self.assertEqual([], list(self.root.iterdir()))

    def test_write_atomic_refuses_a_read_only_target_before_a_copy_exists(self) -> None:
        # Windows refuses to replace a read-only file, where Linux would replace it, so both refuse it before the copy.
        target = self.read_only(self.root / "deploy.config", "previous\n")
        with (
            mock.patch("tempfile.mkstemp", side_effect=AssertionError("a copy was made")),
            self.assertRaises(PermissionError) as raised,
        ):
            fsops.write_atomic(target, b"next\n")
        self.assertEqual(errno.EACCES, raised.exception.errno)
        self.assertEqual(str(target), raised.exception.filename)
        self.assertEqual("previous\n", target.read_text(encoding="utf-8"))
        self.assertEqual(["deploy.config"], sorted(path.name for path in self.root.iterdir()))

    def test_write_atomic_replaces_the_target(self) -> None:
        target = self.root / "info.json"
        target.write_text("previous\n", encoding="utf-8")
        fsops.write_atomic(target, b"next\n")
        self.assertEqual("next\n", target.read_text(encoding="utf-8"))
        self.assertEqual(["info.json"], sorted(path.name for path in self.root.iterdir()))

    @unittest.skipIf(sys.platform == "win32", "Windows keeps no permission bits but the read-only one")
    def test_write_atomic_gives_the_file_the_mode_asked_for_and_the_owner_s_alone_unasked(self) -> None:
        target = self.root / "info.json"
        for asked, write, given in (
            ("a mode", partial(fsops.write_atomic, mode=0o644), 0o644),
            ("none", fsops.write_atomic, 0o600),
        ):
            with self.subTest(asked=asked):
                write(target, b"next\n")
                self.assertEqual(given, stat.S_IMODE(target.stat().st_mode))

    def test_write_atomic_never_writes_through_a_file_already_at_a_temporary_name(self) -> None:
        """A file left or planted beside the target is never opened as the copy, so nothing is written through it."""
        target = self.root / "info.json"
        target.write_text("previous\n", encoding="utf-8")
        leftover = self.root / f".info.json.tmp.{os.getpid()}"
        leftover.write_text("leftover\n", encoding="utf-8")
        fsops.write_atomic(target, b"next\n")
        self.assertEqual("next\n", target.read_text(encoding="utf-8"))
        self.assertEqual("leftover\n", leftover.read_text(encoding="utf-8"))
        self.assertEqual(sorted([leftover.name, "info.json"]), sorted(path.name for path in self.root.iterdir()))

    def test_write_atomic_syncs_the_copy_before_it_replaces_the_target(self) -> None:
        target = self.root / "deploy.config"
        target.write_text("previous\n", encoding="utf-8")
        events: list[str] = []
        real_replace = Path.replace

        def replace(path: Path, destination: Path) -> Path:
            events.append("replace")
            return real_replace(path, destination)

        with (
            mock.patch("os.fsync", side_effect=lambda descriptor: events.append("fsync")),
            mock.patch.object(Path, "replace", replace),
        ):
            fsops.write_atomic(target, b"next\n")
        self.assertEqual(["fsync", "replace"], events)
        self.assertEqual("next\n", target.read_text(encoding="utf-8"))
        self.assertEqual(["deploy.config"], sorted(path.name for path in self.root.iterdir()))

    def test_write_atomic_keeps_the_target_and_removes_its_copy_when_the_sync_fails(self) -> None:
        target = self.root / "deploy.config"
        target.write_text("previous\n", encoding="utf-8")
        with mock.patch("os.fsync", side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError):
            fsops.write_atomic(target, b"next\n")
        self.assertEqual("previous\n", target.read_text(encoding="utf-8"))
        self.assertEqual(["deploy.config"], sorted(path.name for path in self.root.iterdir()))

    def archive(self, *names: str) -> Path:
        """A tar archive holding a file under each name, its content the name itself."""
        archive = self.root / "tree.tar"
        with tarfile.open(archive, "w") as handle:
            for name in names:
                info = tarfile.TarInfo(name)
                info.size = len(name.encode("utf-8"))
                handle.addfile(info, io.BytesIO(name.encode("utf-8")))
        return archive

    def test_extract_archive_strips_leading_slashes_and_extracts_inside_the_destination(self) -> None:
        destination = self.root / "tree"
        fsops.extract_archive(self.archive("/skills/alpha/SKILL.md", "//server/share/notes.md"), destination)
        extracted = {
            path.relative_to(destination).as_posix(): path.read_text(encoding="utf-8")
            for path in destination.rglob("*")
            if path.is_file()
        }
        self.assertEqual(
            {"server/share/notes.md": "//server/share/notes.md", "skills/alpha/SKILL.md": "/skills/alpha/SKILL.md"},
            extracted,
        )

    if not platform_support.WINDOWS:

        def test_extract_archive_keeps_a_drive_qualified_name_inside_the_destination_where_it_is_relative(self) -> None:
            # Off Windows C: is a directory name like any other, so the member lands under the destination.
            destination = self.root / "tree"
            fsops.extract_archive(self.archive("C:/Windows/notes.md"), destination)
            self.assertEqual("C:/Windows/notes.md", (destination / "C:" / "Windows" / "notes.md").read_text("utf-8"))

    def test_extract_archive_refuses_a_drive_qualified_name_and_one_leading_outside_the_destination(self) -> None:
        drive = (("C:/Windows/notes.md", tarfile.AbsolutePathError),) if platform_support.WINDOWS else ()
        for name, refusal in (
            *drive,
            ("../notes.md", tarfile.OutsideDestinationError),
            ("/../notes.md", tarfile.OutsideDestinationError),
            ("skills/../../notes.md", tarfile.OutsideDestinationError),
        ):
            with self.subTest(name=name):
                destination = self.root / "tree"
                with self.assertRaises(refusal):
                    fsops.extract_archive(self.archive(name), destination)
                self.assertFalse((self.root / "notes.md").exists())
