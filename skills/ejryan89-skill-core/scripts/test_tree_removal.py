"""Regression tests for the one removal of a folder that may hold read-only files."""

from __future__ import annotations

import errno
import os
import stat
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import tree_removal
from test_file_presence import link_directory


class RemoveTreeTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="tree-removal-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.tree = self.root / "tree"
        (self.tree / "objects").mkdir(parents=True)
        self.held = self.tree / "objects" / "held"
        self.held.write_text("held\n", encoding="utf-8")
        (self.tree / "beside").write_text("beside\n", encoding="utf-8")

    def refuse(self, name: str, *, while_read_only: bool = False) -> list[str]:
        """Refuse each deletion of an entry called `name` with the platform's PermissionError, or, as Windows does,
        only while the file is read-only. Returns the entry of each refusal."""
        refusals: list[str] = []

        def refusing(real: Callable[..., None]) -> Callable[..., None]:
            def delete(path: Any, **options: Any) -> None:
                entry = Path(os.fspath(path))
                if entry.name == name:
                    mode = os.lstat(path, **options).st_mode
                    if not while_read_only or not mode & stat.S_IWUSR:
                        refusals.append(name)
                        raise PermissionError(errno.EACCES, "Access is denied", os.fspath(path))
                real(path, **options)

            return delete

        for function in ("os.unlink", "os.rmdir"):
            module, _, attribute = function.partition(".")
            patcher = mock.patch(function, refusing(getattr(sys.modules[module], attribute)))
            patcher.start()
            self.addCleanup(patcher.stop)
        return refusals

    def test_a_read_only_file_whose_deletion_is_refused_is_made_writable_and_deleted(self) -> None:
        self.held.chmod(stat.S_IREAD)
        refusals = self.refuse("held", while_read_only=True)
        tree_removal.remove_tree(self.tree)
        self.assertEqual(["held"], refusals)
        self.assertFalse(self.tree.exists())

    def test_a_file_still_refused_raises_its_error_and_stays_readable(self) -> None:
        before = [stat.S_IMODE(path.stat().st_mode) for path in (self.held, self.held.parent, self.tree)]
        self.refuse("held")
        with self.assertRaises(PermissionError):
            tree_removal.remove_tree(self.tree)
        self.assertEqual("held\n", self.held.read_text(encoding="utf-8"))
        self.assertEqual(
            before, [stat.S_IMODE(path.stat().st_mode) for path in (self.held, self.held.parent, self.tree)]
        )

    def test_ignoring_errors_deletes_all_but_what_is_refused(self) -> None:
        self.refuse("held")
        tree_removal.remove_tree(self.tree, ignore_errors=True)
        self.assertEqual([self.held.parent], list(self.tree.iterdir()))
        self.assertEqual("held\n", self.held.read_text(encoding="utf-8"))
        tree_removal.remove_tree(self.root / "absent", ignore_errors=True)

    def test_a_link_is_deleted_and_never_followed_nor_its_target_changed_when_refused(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "kept.txt").write_text("kept\n", encoding="utf-8")
        link_directory(outside, self.tree / "link")
        outside.chmod(0o444)
        self.addCleanup(outside.chmod, 0o755)
        before = stat.S_IMODE(outside.stat().st_mode)
        with self.subTest("refused"):
            refusals = self.refuse("link")
            with self.assertRaises(PermissionError):
                tree_removal.remove_tree(self.tree)
            self.assertEqual(["link"], refusals)
            self.assertEqual(before, stat.S_IMODE(outside.stat().st_mode))
        mock.patch.stopall()
        with self.subTest("deleted"):
            tree_removal.remove_tree(self.tree)
            self.assertFalse(self.tree.exists())
        outside.chmod(0o755)
        self.assertEqual("kept\n", (outside / "kept.txt").read_text(encoding="utf-8"))

    def test_only_a_refused_deletion_is_retried(self) -> None:
        refused = PermissionError(errno.EACCES, "Permission denied")
        busy = OSError(errno.EBUSY, "Device or resource busy")
        for function, error in ((os.scandir, refused), (os.open, refused), (os.unlink, busy)):
            with self.subTest(function=function.__name__), self.assertRaises(OSError) as raised:
                tree_removal.retry_writable(function, str(self.held), error)
            self.assertIs(error, raised.exception)
        absent = str(self.tree / "absent")
        with self.assertRaises(PermissionError) as kept:
            tree_removal.retry_writable(os.unlink, absent, refused)
        self.assertIs(refused, kept.exception)
