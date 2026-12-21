"""Regression tests for the one rename that refuses an existing destination."""

from __future__ import annotations

import errno
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ctypes_bindings
import refusing_rename


class RenameOrRefuseTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="refusing-rename-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "moved"
        self.source.mkdir()
        (self.source / "owner.json").write_text("{}", encoding="utf-8")
        self.destination = self.root / "lock"

    def test_a_free_destination_is_renamed_onto(self) -> None:
        refusing_rename.rename_or_refuse(self.source, self.destination)
        self.assertEqual(["lock"], [item.name for item in self.root.iterdir()])
        self.assertTrue((self.destination / "owner.json").is_file())

    def test_an_empty_folder_another_process_made_at_the_destination_is_never_replaced(self) -> None:
        # A POSIX rename replaces an empty folder; this rename refuses it on every platform.
        self.destination.mkdir()
        with self.assertRaises(FileExistsError) as raised:
            refusing_rename.rename_or_refuse(self.source, self.destination)
        self.assertEqual(str(self.destination), raised.exception.filename)
        self.assertEqual([], list(self.destination.iterdir()))
        self.assertTrue((self.source / "owner.json").is_file())

    def test_macos_and_linux_without_the_no_replace_rename_rename_nothing_and_refuse(self) -> None:
        # Fail closed: rename(2) would replace an empty folder made at the destination, so nothing is renamed.
        unavailable = ctypes_bindings.NoReplaceRename(renamex_np=mock.Mock(return_value=-1), renameat2=None)
        for name, patched in (
            ("missing", mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("none here"))),
            (
                "refused by the file system",
                mock.patch.object(ctypes_bindings, "no_replace_rename", return_value=unavailable),
            ),
        ):
            with (
                self.subTest(name),
                patched,
                mock.patch.object(ctypes_bindings, "errno_after", return_value=errno.ENOSYS),
                mock.patch.object(refusing_rename, "RENAME_REPLACES", True),
                self.assertRaises(OSError) as raised,
            ):
                refusing_rename.rename_or_refuse(self.source, self.destination)
            self.assertEqual(errno.ENOTSUP, raised.exception.errno)
            self.assertEqual(
                (str(self.source), str(self.destination)), (raised.exception.filename, raised.exception.filename2)
            )
            self.assertEqual("no rename here refuses an existing destination", raised.exception.strerror)
            self.assertFalse(self.destination.exists())
            self.assertTrue((self.source / "owner.json").is_file())

    def test_windows_renames_with_its_own_rename_which_refuses_an_existing_destination(self) -> None:
        with (
            mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("none on Windows")),
            mock.patch.object(refusing_rename, "RENAME_REPLACES", False),
        ):
            refusing_rename.rename_or_refuse(self.source, self.destination)
        self.assertTrue((self.destination / "owner.json").is_file())

    def test_rename_replaces_on_macos_and_linux_alone(self) -> None:
        # Pinned to the platform's own name, not to the constant under test.
        self.assertEqual(sys.platform != "win32", refusing_rename.RENAME_REPLACES)

    def test_windows_refusal_names_the_destination_as_the_no_replace_rename_does(self) -> None:
        # Windows' rename names the source first; the refusal names the destination on every platform.
        self.destination.mkdir()
        refused = FileExistsError(errno.EEXIST, "exists", str(self.source), None, str(self.destination))
        with (
            mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("none on Windows")),
            mock.patch.object(refusing_rename, "RENAME_REPLACES", False),
            mock.patch.object(Path, "rename", side_effect=refused),
            # The refusal's text is EEXIST's as the platform words it; the test words it, so no platform's text is
            # asserted.
            mock.patch.object(os, "strerror", side_effect=lambda code: f"refused with {code}"),
            self.assertRaises(FileExistsError) as raised,
        ):
            refusing_rename.rename_or_refuse(self.source, self.destination)
        self.assertEqual((str(self.destination), None), (raised.exception.filename, raised.exception.filename2))
        self.assertEqual(
            (errno.EEXIST, f"refused with {errno.EEXIST}"), (raised.exception.errno, raised.exception.strerror)
        )

    def test_a_path_holding_a_nul_byte_is_refused_with_its_reason_before_anything_is_looked_up(self) -> None:
        # As os.rename refuses one where the fallback renames, and before the no-replace rename is looked up.
        with mock.patch.object(ctypes_bindings, "no_replace_rename") as looked_up:
            for source, destination in ((self.root / "mo\0ved", self.destination), (self.source, self.root / "lo\0ck")):
                with self.subTest(source=source.name, destination=destination.name):
                    with self.assertRaises(ValueError) as raised:
                        refusing_rename.rename_refusing_existing(source, destination)
                    self.assertEqual("embedded null byte", str(raised.exception))
        looked_up.assert_not_called()
        self.assertFalse(self.destination.exists())
        self.assertTrue((self.source / "owner.json").is_file())
