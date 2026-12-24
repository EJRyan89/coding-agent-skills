"""suite_copies_differ, pinned: which of a pull request's snapshot copies of the files the skill-audit condition
measures with differ from the deployed ones, each copy judged by its place before any read."""

from __future__ import annotations

import functools
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import review_runtime
import skill_roots


class SuiteCopiesDifferTests(unittest.TestCase):
    """Which of a snapshot's copies of the files the skill-audit condition measures with differ from the deployed
    ones: a copy that is a link, a folder, or absent is listed and never read, the condition's entry included, so a
    pull request that takes the entry away still has the rest compared."""

    REFERENCE = "suite:skill-audit"

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        deployed = self.root / "deployed skills"
        owner = deployed / "audit-skill" / "scripts"
        owner.mkdir(parents=True)
        (owner / "review_input.py").write_bytes(b"import os\n")
        (owner / "skill_inventory.py").write_bytes(b"import flat_text\n")
        (owner / "audit_findings.py").write_bytes(b"# reads a report\n")
        patch = mock.patch.object(skill_roots, "SKILLS_ROOT", deployed)
        patch.start()
        self.addCleanup(patch.stop)
        self.deployed = {
            f"skills/{name.removeprefix('suite:')}": path
            for name, path in review_runtime.suite_condition_files(self.REFERENCE).items()
        }
        self.source = self.root / "snapshot"
        for relative, path in self.deployed.items():
            (self.source / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.source / relative).write_bytes(path.read_bytes())
        # Bytes the same as a deployed copy, outside the snapshot: a link to them that were read would compare equal.
        self.outside = self.root / "outside"
        self.outside.mkdir()

    def differs(self) -> list[str] | None:
        return review_runtime.suite_copies_differ(self.REFERENCE, self.source)

    def test_every_copy_the_same_bytes_differs_in_none(self) -> None:
        self.assertIn("skills/ejryan89-skill-core/scripts/flat_text.py", self.deployed)
        self.assertEqual([], self.differs())

    def test_a_copy_that_is_a_link_a_folder_or_absent_is_listed_and_never_read(self) -> None:
        entry = next(iter(self.deployed))
        self.assertEqual("skills/audit-skill/scripts/review_input.py", entry)
        for relative in (entry, "skills/ejryan89-skill-core/scripts/flat_text.py"):
            copy = self.source / relative
            same = copy.read_bytes()
            target = self.outside / copy.name
            target.write_bytes(same)
            forms: dict[str, Callable[[], None]] = {
                "a link out of the snapshot": functools.partial(copy.symlink_to, target),
                "a folder": copy.mkdir,
                "absent": lambda: None,
            }
            for form, make in forms.items():
                with self.subTest(relative, form=form):
                    copy.unlink()
                    make()
                    try:
                        self.assertEqual([relative], self.differs())
                    finally:
                        if copy.is_dir() and not copy.is_symlink():
                            copy.rmdir()
                        elif copy.is_symlink():
                            copy.unlink()
                        copy.write_bytes(same)

    def test_a_copy_reached_through_a_folder_linked_out_of_the_snapshot_is_listed_and_never_read(self) -> None:
        # The copy itself is a plain file, so only its place, judged after links resolve, keeps it out.
        folder = self.source / "skills" / "ejryan89-skill-core" / "scripts"
        linked = self.outside / "scripts"
        shutil.copytree(folder, linked)
        shutil.rmtree(folder)
        folder.symlink_to(linked, target_is_directory=True)
        copies = sorted(relative for relative in self.deployed if relative.startswith("skills/ejryan89-skill-core/"))
        self.assertIn("skills/ejryan89-skill-core/scripts/flat_text.py", copies)
        self.assertEqual(copies, self.differs())

    def test_a_snapshot_holding_only_the_entry_s_skill_folder_lists_every_copy(self) -> None:
        shutil.rmtree(self.source / "skills")
        (self.source / "skills" / "audit-skill").mkdir(parents=True)
        self.assertEqual(sorted(self.deployed), self.differs())

    def test_a_snapshot_without_the_entry_s_skill_folder_still_compares_the_core_copies_it_holds(self) -> None:
        shutil.rmtree(self.source / "skills" / "audit-skill")
        self.assertEqual(
            sorted(relative for relative in self.deployed if relative.startswith("skills/audit-skill/")), self.differs()
        )

    def test_a_snapshot_holding_nothing_of_the_suite_s_compares_nothing(self) -> None:
        shutil.rmtree(self.source / "skills")
        self.source.mkdir(exist_ok=True)
        self.assertIsNone(self.differs())
