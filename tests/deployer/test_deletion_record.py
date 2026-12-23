"""A copy the deployer judged its own is deleted file by file, each file hashed again just before its unlink against
the record its journal holds of the second look, so a file written or added after that look is kept and named, never
deleted unread; and what a stopped deletion leaves is finished only against that record, or kept and named.

Each write after the second look is injected through fsops, never by timing.
"""

from __future__ import annotations

import contextlib
import errno
import io
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast, override
from unittest import mock

from harness import DeployerTestCase, backup_entry, install_entry

from deployer import fsops, hashing, journal, pipeline, platform_support
from deployer.context import Context
from deployer.names import JOURNAL_FILE, deletion_name, transient_name
from deployer.recovery_io import DISK, PreviewIO

RUN = "20260101-000000-dele"
PREVIOUS = "previous alpha\n"


class Killed(BaseException):
    """The process ending partway, as a kill would."""


class DeletionRecordTests(DeployerTestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.transient = self.skills_dir / transient_name("alpha")
        self.deletion = self.skills_dir / deletion_name("alpha")
        self.journal_file = self.staging_run(RUN) / JOURNAL_FILE

    # The copy, its journal, and the two ways a committed run settles it.

    def backup(self) -> dict[str, Any]:
        """An unkept transient backup of alpha holding two files, and the entry the run journaled for it."""
        self.write(self.skills_dir / "alpha" / "SKILL.md", "installed alpha\n")
        self.write(self.transient / "SKILL.md", PREVIOUS)
        self.write(self.transient / "notes.md", PREVIOUS)
        entry = backup_entry("alpha", hashing.hash_path(self.transient), False, RUN)
        self.journal_file.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        return entry

    def finalize(self, entry: dict[str, Any]) -> None:
        record = journal.Journal(self.journal_file, RUN)
        record.entries.append(cast(journal.BackupEntry, entry))
        pipeline._finalize(cast(Context, SimpleNamespace(paths=self.paths)), record, RUN)

    def recover(self, entry: dict[str, Any]) -> None:
        self.assertTrue(journal._finish_backup(DISK, self.paths, RUN, cast(journal.BackupEntry, entry)))

    def settles(self) -> tuple[tuple[str, Callable[[dict[str, Any]], None]], ...]:
        return (("finalization", self.finalize), ("recovery", self.recover))

    def recorded(self) -> list[dict[str, Any]]:
        lines = self.journal_file.read_text(encoding="utf-8").splitlines()
        return [entry for entry in map(json.loads, lines) if entry["op"] == "delete"]

    @contextmanager
    def at_the_deletion_name(self, act: Callable[[Path], object]) -> Iterator[list[str]]:
        """Run `act` on the copy once it is at its deletion name, after the second look and before the first unlink,
        as a writer the second look did not see would act, yielding the warnings settling gives."""
        warnings: list[str] = []
        real_move = fsops.move

        def move(source: Path, destination: Path) -> None:
            real_move(source, destination)
            if destination.name.startswith(deletion_name("alpha")):
                act(destination)

        with mock.patch.object(fsops, "move", move), mock.patch.object(DISK, "warn", side_effect=warnings.append):
            yield warnings

    def reset(self) -> None:
        fsops.remove(self.skills_dir)
        self.journal_file.write_text("", encoding="utf-8")

    # A committed run's transient backup.

    def test_an_unchanged_copy_is_deleted_against_the_record_the_journal_holds_of_its_second_look(self) -> None:
        for path, settle in self.settles():
            with self.subTest(path=path):
                settle(self.backup())
                self.assertFalse(self.transient.exists())
                self.assertFalse(self.deletion.exists())
                self.assertEqual(
                    [
                        {
                            "op": "delete",
                            "item": "alpha",
                            "at": deletion_name("alpha"),
                            "files": {
                                "SKILL.md": hashing.file_hash(PREVIOUS.encode()),
                                "notes.md": hashing.file_hash(PREVIOUS.encode()),
                            },
                        }
                    ],
                    self.recorded(),
                )
                self.reset()

    def test_a_file_written_after_the_second_look_is_kept_and_named_and_the_deletion_stops_there(self) -> None:
        for path, settle in self.settles():
            with self.subTest(path=path):
                entry = self.backup()
                with self.at_the_deletion_name(
                    lambda copy: (copy / "notes.md").write_text("written after the look\n", encoding="utf-8")
                ) as warnings:
                    settle(entry)
                self.assertEqual(["notes.md"], sorted(child.name for child in self.deletion.iterdir()))
                self.assertEqual("written after the look\n", (self.deletion / "notes.md").read_text(encoding="utf-8"))
                self.assertEqual(1, len(warnings), warnings)
                self.assertIn(f"{self.shown(self.deletion / 'notes.md')} changed or was added", warnings[0])
                self.assertIn(f"then delete {self.shown(self.deletion)}", warnings[0])
                self.reset()

    def test_a_file_added_after_the_second_look_is_kept_with_the_rest_and_named(self) -> None:
        for path, settle in self.settles():
            with self.subTest(path=path):
                entry = self.backup()
                with self.at_the_deletion_name(
                    lambda copy: (copy / "late.md").write_text("added after the look\n", encoding="utf-8")
                ) as warnings:
                    settle(entry)
                # Files go in sorted order: SKILL.md matched its record, late.md has none, so it and notes.md stay.
                self.assertEqual(["late.md", "notes.md"], sorted(child.name for child in self.deletion.iterdir()))
                self.assertEqual(1, len(warnings), warnings)
                self.assertIn(f"{self.shown(self.deletion / 'late.md')} changed or was added", warnings[0])
                self.reset()

    def test_a_deletion_killed_partway_is_finished_against_its_record_by_the_next_recovery(self) -> None:
        real_remove = fsops.remove_file

        def remove_file(target: Path) -> None:
            if target == self.deletion / "notes.md":
                raise Killed
            real_remove(target)

        for path, settle in self.settles():
            with self.subTest(path=path):
                entry = self.backup()

                with mock.patch.object(fsops, "remove_file", remove_file), self.assertRaises(Killed):
                    settle(entry)
                self.assertEqual(["notes.md"], sorted(child.name for child in self.deletion.iterdir()))
                warnings: list[str] = []
                with mock.patch.object(DISK, "warn", side_effect=warnings.append):
                    self.recover(entry)
                self.assertEqual([], warnings)
                self.assertFalse(self.deletion.exists())
                self.reset()

    def test_a_leftover_with_no_record_is_kept_and_named_and_the_run_deletes_its_copy_under_a_spare_name(
        self,
    ) -> None:
        for path, settle in self.settles():
            with self.subTest(path=path):
                entry = self.backup()
                self.write(self.deletion / "left.md", "an earlier run's leftover\n")
                warnings: list[str] = []
                with mock.patch.object(DISK, "warn", side_effect=warnings.append):
                    settle(entry)
                self.assertEqual(["left.md"], sorted(child.name for child in self.deletion.iterdir()))
                self.assertFalse(self.transient.exists())
                self.assertEqual(
                    sorted(["alpha", deletion_name("alpha")]), sorted(p.name for p in self.skills_dir.iterdir())
                )
                self.assertEqual(1, len(warnings), warnings)
                self.assertIn(f"stays at {self.shown(self.deletion)}: no record of what it held remains", warnings[0])
                self.assertIn(f"then delete {self.shown(self.deletion)}", warnings[0])
                [record] = self.recorded()
                self.assertNotEqual(deletion_name("alpha"), record["at"])
                self.assertTrue(record["at"].startswith(f"{deletion_name('alpha')}."))
                self.reset()

    def test_a_leftover_whose_delete_line_was_cut_off_has_no_record_and_is_kept(self) -> None:
        # Only an interruption cuts a line, and recovery drops a cut last line as torn; a copy at the deletion name
        # whose line was cut off therefore has no record, and is kept and named, never deleted unread.
        entry = self.backup()
        line = json.dumps(
            {
                "op": "delete",
                "item": "alpha",
                "at": deletion_name("alpha"),
                "files": {"SKILL.md": hashing.file_hash(PREVIOUS.encode())},
            }
        )
        with self.journal_file.open("a", encoding="utf-8") as handle:
            handle.write(line[: len(line) // 2])
        self.assertIsNotNone(journal._read_entries(self.journal_file, RUN).torn)
        fsops.move(self.transient, self.deletion)
        warnings: list[str] = []
        with mock.patch.object(DISK, "warn", side_effect=warnings.append):
            journal._finish_deletion(DISK, journal._deleting(self.paths, RUN, cast(journal.BackupEntry, entry)))
        self.assertEqual(["SKILL.md", "notes.md"], sorted(child.name for child in self.deletion.iterdir()))
        self.assertEqual(1, len(warnings), warnings)
        self.assertIn("no record of what it held remains", warnings[0])

    def test_a_recovery_after_a_cut_delete_line_judges_the_copy_again_and_appends_its_record_on_a_line_of_its_own(
        self,
    ) -> None:
        # A kill while the delete line was written leaves it cut and the copy at its checking name, since the line goes
        # before the rename. Recovery drops the line, cuts it off the journal before it appends the record of its own
        # deletion, and puts the copy back and judges it, deleting nothing unread.
        entry = self.backup()
        cut = '{"op":"delete","item":"alpha","at":".alpha.deploying-del","fi'
        with self.journal_file.open("a", encoding="utf-8") as handle:
            handle.write(cut)
        fsops.move(self.transient, self.skills_dir / ".alpha.deploying-chk")
        before_append: list[str] = []
        real_append = fsops.append_line

        def append_line(path: Path, line: str) -> None:
            before_append.append(path.read_text(encoding="utf-8"))
            real_append(path, line)

        warnings: list[str] = []
        with (
            mock.patch.object(journal, "_committed_run_id", return_value=RUN),
            mock.patch.object(fsops, "append_line", append_line),
            mock.patch.object(DISK, "warn", side_effect=warnings.append),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertTrue(journal._recover_run(self.paths, self.staging_run(RUN)))
        self.assertEqual([json.dumps(entry) + "\n"], before_append)
        self.assertEqual(1, len(warnings), warnings)
        self.assertIn(f"Dropped the unterminated last line of run {RUN}'s journal", warnings[0])
        self.assertEqual(["alpha"], sorted(path.name for path in self.skills_dir.iterdir()))
        self.assertFalse(self.journal_file.exists())

    def test_a_copy_that_is_a_file_is_recorded_under_the_empty_path_and_deleted(self) -> None:
        self.write(self.skills_dir / "doc.md", "installed doc\n")
        transient = self.skills_dir / transient_name("doc.md")
        self.write(transient, PREVIOUS)
        entry = backup_entry("doc.md", hashing.hash_path(transient), False, RUN)
        self.journal_file.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        self.recover(entry)
        self.assertFalse(transient.exists())
        self.assertEqual(
            [
                {
                    "op": "delete",
                    "item": "doc.md",
                    "at": deletion_name("doc.md"),
                    "files": {"": hashing.file_hash(PREVIOUS.encode())},
                }
            ],
            self.recorded(),
        )

    def test_the_dry_run_s_preview_of_a_recorded_deletion_gives_the_recovery_s_warnings(self) -> None:
        entry = self.backup()
        with self.at_the_deletion_name(
            lambda copy: (copy / "notes.md").write_text("written after the look\n", encoding="utf-8")
        ):
            self.finalize(entry)
        before = sorted(path.name for path in self.deletion.iterdir())
        self.write(self.transient / "SKILL.md", PREVIOUS)
        self.write(self.transient / "notes.md", PREVIOUS)
        preview = PreviewIO()
        self.assertTrue(journal._finish_backup(preview, self.paths, RUN, cast(journal.BackupEntry, entry)))
        warnings: list[str] = []
        with mock.patch.object(DISK, "warn", side_effect=warnings.append):
            self.recover(entry)
        self.assertEqual([f"  WARNING: {line}" for line in warnings], preview.lines)
        self.assertEqual(before, sorted(path.name for path in self.deletion.iterdir()))

    # A rollback's removal of the copy the run installed.

    def test_a_rollback_keeps_and_names_a_file_written_after_the_second_look_and_still_restores(self) -> None:
        installed = self.skills_dir / "alpha"
        self.write(installed / "SKILL.md", "installed alpha\n")
        self.write(installed / "notes.md", "installed notes\n")
        entry = install_entry("alpha", hashing.hash_path(installed))
        self.journal_file.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        with self.at_the_deletion_name(
            lambda copy: (copy / "notes.md").write_text("written after the look\n", encoding="utf-8")
        ) as warnings:
            self.assertTrue(journal._undo_install(DISK, self.paths, RUN, cast(journal.InstallEntry, entry), None))
        self.assertFalse(installed.exists())
        self.assertEqual(["notes.md"], sorted(child.name for child in self.deletion.iterdir()))
        self.assertEqual(1, len(warnings), warnings)
        self.assertIn(f"{self.shown(self.deletion / 'notes.md')} changed or was added", warnings[0])

    # The journal line.

    def test_a_delete_line_is_read_and_a_malformed_one_refused(self) -> None:
        good = {
            "op": "delete",
            "item": "alpha",
            "at": deletion_name("alpha"),
            "files": {"a/b.md": hashing.file_hash(b"x")},
        }
        self.assertTrue(journal.valid_entry(good, RUN))
        self.assertTrue(journal.valid_entry({**good, "at": f"{deletion_name('alpha')}.0123abcd"}, RUN))
        self.assertTrue(journal.valid_entry({**good, "files": {"": hashing.file_hash(b"x")}}, RUN))
        for bad in (
            {**good, "at": deletion_name("beta")},
            {**good, "at": f"{deletion_name('alpha')}.nothex!!"},
            {**good, "files": {"a/b.md": "sha256:short"}},
            {**good, "files": {"../b.md": hashing.file_hash(b"x")}},
            {**good, "files": {"a//b.md": hashing.file_hash(b"x")}},
            {**good, "files": {"/b.md": hashing.file_hash(b"x")}},
            {**good, "files": {"": hashing.file_hash(b"x"), "b.md": hashing.file_hash(b"x")}},
            {**good, "files": ["a/b.md"]},
            {key: value for key, value in good.items() if key != "files"},
        ):
            with self.subTest(bad=bad):
                self.assertFalse(journal.valid_entry(bad, RUN))

    def test_a_record_the_journal_cannot_take_keeps_the_copy_beside_its_item(self) -> None:
        entry = self.backup()
        real_append = fsops.append_line

        def append_line(path: Path, line: str) -> None:
            if '"op":"delete"' in line:
                raise OSError(errno.ENOSPC, "No space left on device", str(path))
            real_append(path, line)

        warnings: list[str] = []
        with (
            mock.patch.object(fsops, "append_line", append_line),
            mock.patch.object(DISK, "warn", side_effect=warnings.append),
        ):
            self.recover(entry)
        self.assertEqual(["SKILL.md", "notes.md"], sorted(child.name for child in self.transient.iterdir()))
        self.assertEqual(1, len(warnings), warnings)
        self.assertIn("could not be deleted, so it stays at", warnings[0])

    def shown(self, path: Path) -> str:
        return platform_support.normalize(path)
