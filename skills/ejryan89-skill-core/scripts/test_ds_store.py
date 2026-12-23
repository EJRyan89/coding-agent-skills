"""Regression tests for the one test of whether a file is the `.DS_Store` macOS Finder wrote."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ds_store import is_ds_store

# The first bytes Finder writes in a .DS_Store, read from one Finder wrote and written out so the rule is held to them,
# not to the constant: the alignment word 0x00000001, then the magic number "Bud1", big-endian.
HEADER = b"\x00\x00\x00\x01\x42\x75\x64\x31"


class DsStoreTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def write(self, name: str, content: bytes) -> Path:
        path = self.folder / name
        path.write_bytes(content)
        return path

    def test_a_ds_store_that_opens_with_finders_header_is_finders(self) -> None:
        self.assertTrue(is_ds_store(self.write(".DS_Store", HEADER + b"\x00\x00\x10\x00" + b"\x00" * 64)))
        self.assertTrue(is_ds_store(self.write(".DS_Store", HEADER)), "the header alone is enough")

    def test_a_name_alone_never_decides_it(self) -> None:
        cases = {
            "no header": (".DS_Store", b"my own notes, long enough\n"),
            "cut short of the header": (".DS_Store", HEADER[:7]),
            "empty": (".DS_Store", b""),
            "another alignment word": (".DS_Store", b"\x00\x00\x00\x02Bud1"),
            "another magic number": (".DS_Store", b"\x00\x00\x00\x01Bud2"),
            "the header under another name": ("DS_Store", HEADER),
            "the header under another case": (".ds_store", HEADER),
            "a name that only starts with it": (".DS_Store.bak", HEADER),
        }
        for case, (name, content) in cases.items():
            with self.subTest(case=case):
                path = self.write(name, content)
                self.assertFalse(is_ds_store(path))
                path.unlink()

    def test_only_a_file_named_ds_store_is_opened(self) -> None:
        other = self.write("notes.md", HEADER)
        finders = self.write(".DS_Store", HEADER)
        with mock.patch.object(Path, "open", side_effect=AssertionError("opened")):
            self.assertFalse(is_ds_store(other))
        real = Path.open
        opened: list[Path] = []

        def recording(path: Path, *arguments: Any, **keywords: Any) -> Any:
            opened.append(path)
            return real(path, *arguments, **keywords)

        with mock.patch.object(Path, "open", recording):
            self.assertTrue(is_ds_store(finders))
        self.assertEqual([finders], opened)

    def test_a_file_that_cannot_be_opened_or_read_is_not_finders(self) -> None:
        path = self.write(".DS_Store", HEADER)
        with mock.patch.object(Path, "open", side_effect=PermissionError("synthetic refusal")):
            self.assertFalse(is_ds_store(path))
        self.assertFalse(is_ds_store(self.folder / "absent" / ".DS_Store"))
