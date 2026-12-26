"""Regression tests for the one test of whether a path is a symbolic link or a Windows junction."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from link_probe import (
    UnreadableLink,
    is_link_kept_as_folder,
    is_link_or_junction,
    is_plain_directory,
    is_plain_file,
    link_text,
)

# The value Windows gives a reparse point's attribute, written out so the rule is held to it, not to the constant.
REPARSE_POINT = 0x400


def link_folder(target: Path, link: Path) -> None:
    """A real link to a folder: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def metadata(mode: int, attributes: int = 0) -> os.stat_result:
    """A listing's `lstat` result, as far as the probe reads it."""
    return cast(os.stat_result, SimpleNamespace(st_mode=mode, st_file_attributes=attributes))


class LinkProbeTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.folder = self.root / "folder"
        self.folder.mkdir()
        self.file = self.root / "file.txt"
        self.file.write_text("text\n", encoding="utf-8")

    def test_a_plain_folder_and_file_are_no_links(self) -> None:
        self.assertFalse(is_link_or_junction(self.folder))
        self.assertFalse(is_link_or_junction(self.file))
        self.assertTrue(is_plain_directory(self.folder))
        self.assertTrue(is_plain_file(self.file))
        self.assertFalse(is_plain_directory(self.file))
        self.assertFalse(is_plain_file(self.folder))

    def test_a_link_to_a_folder_is_a_link_and_never_plain(self) -> None:
        link = self.root / "link"
        link_folder(self.folder, link)
        self.assertTrue(is_link_or_junction(link))
        self.assertTrue(is_link_or_junction(link, os.lstat(link)))
        self.assertFalse(is_plain_directory(link))
        self.assertFalse(is_plain_file(link))

    def test_a_dangling_link_is_still_a_link(self) -> None:
        gone = self.root / "gone"
        gone.mkdir()
        link = self.root / "dangling"
        link_folder(gone, link)
        gone.rmdir()
        self.assertTrue(is_link_or_junction(link))
        self.assertFalse(is_plain_directory(link))

    def test_a_symbolic_link_is_judged_from_its_own_mode(self) -> None:
        self.assertTrue(is_link_or_junction(self.file, metadata(stat.S_IFLNK)))
        self.assertFalse(is_plain_file(self.file, metadata(stat.S_IFLNK)))

    def test_any_reparse_point_is_a_link_where_the_platform_marks_one(self) -> None:
        with mock.patch.object(stat, "FILE_ATTRIBUTE_REPARSE_POINT", REPARSE_POINT, create=True):
            for mode in (stat.S_IFDIR, stat.S_IFREG):
                with self.subTest(mode=mode):
                    self.assertTrue(is_link_or_junction(self.folder, metadata(mode, REPARSE_POINT)))
                    self.assertFalse(is_link_or_junction(self.folder, metadata(mode, 0x20)))
            self.assertFalse(is_plain_directory(self.folder, metadata(stat.S_IFDIR, REPARSE_POINT)))
            self.assertFalse(is_plain_file(self.file, metadata(stat.S_IFREG, REPARSE_POINT)))
            self.assertTrue(is_plain_file(self.file, metadata(stat.S_IFREG, 0x20)))

    def test_a_link_is_kept_as_a_folder_only_where_windows_marks_it_as_one(self) -> None:
        folder, plain = 0x10, 0x20
        with mock.patch.object(stat, "FILE_ATTRIBUTE_REPARSE_POINT", REPARSE_POINT, create=True):
            for mode, attributes, kept in (
                (stat.S_IFLNK, REPARSE_POINT | folder, True),
                (stat.S_IFDIR, REPARSE_POINT | folder, True),
                (stat.S_IFLNK, REPARSE_POINT | plain, False),
                (stat.S_IFLNK, 0, False),
                (stat.S_IFDIR, folder, False),
            ):
                with self.subTest(mode=mode, attributes=attributes):
                    self.assertEqual(kept, is_link_kept_as_folder(self.folder, metadata(mode, attributes)))

    def test_a_path_that_cannot_be_read_is_raised_by_the_probe_and_plain_to_neither_test(self) -> None:
        missing = self.root / "missing"
        with self.assertRaises(FileNotFoundError):
            is_link_or_junction(missing)
        self.assertFalse(is_plain_directory(missing))
        self.assertFalse(is_plain_file(missing))

        def refused(path: Any) -> os.stat_result:
            raise PermissionError(13, "Permission denied", str(path))

        with mock.patch.object(os, "lstat", refused):
            with self.assertRaises(PermissionError):
                is_link_or_junction(self.folder)
            self.assertFalse(is_plain_directory(self.folder))
            self.assertFalse(is_plain_file(self.file))


class LinkTextTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "the text asserted is a link's as Linux and macOS keep it")
    def test_a_link_s_text_is_returned_as_written_with_repeated_separators_kept(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            link = Path(temporary) / "link"
            link.symlink_to("a//b")
            self.assertEqual("a//b", link_text(link))

    def test_a_reparse_point_windows_cannot_read_raises_an_oserror_that_gives_the_reason(self) -> None:
        # Windows's os.readlink raises ValueError for a reparse point other than a symbolic link or a junction.
        with (
            mock.patch.object(os, "readlink", side_effect=ValueError("not a symbolic link")),
            self.assertRaises(UnreadableLink) as raised,
        ):
            link_text("alias")
        self.assertIsInstance(raised.exception, OSError)
        self.assertEqual("not a symbolic link", str(raised.exception))
        self.assertIsInstance(raised.exception.__cause__, ValueError)

    def test_any_other_oserror_is_raised_as_it_is(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            (Path(temporary) / "file").write_text("", encoding="utf-8")
            with self.assertRaises(OSError) as raised:
                link_text(Path(temporary) / "file")
        self.assertNotIsInstance(raised.exception, UnreadableLink)
