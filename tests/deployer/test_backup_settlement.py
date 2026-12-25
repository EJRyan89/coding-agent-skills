"""One rule settles a committed run's transient backup, whether the run's own finalization or a later recovery meets it.

Each row puts the same backup on disk and runs it through pipeline._finalize and through recovery's _finish_backup,
which must leave the same tree and give the same warnings. The last tests hold that "When recovery fails" in
docs/recovery.md names every stop recovery makes, and how those stops are found.
"""

from __future__ import annotations

import ast
import contextlib
import errno
import os
import sys
import unittest
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast, override
from unittest import mock

import ctypes_bindings
import file_presence
from harness import REPOSITORY_ROOT, DeployerTestCase, backup_entry, make_directory_link
from markdown_sections import markdown_section

from deployer import fsops, hashing, journal, pipeline
from deployer.context import Context
from deployer.errors import DeployError
from deployer.names import deletion_name, transient_name
from deployer.recovery_io import DISK, PreviewIO

RUN = "20260101-000000-sett"
# The name a copy takes while the deployer judges whether to delete it, pinned as its own literal.
CHECKING = ".alpha.deploying-chk"
PREVIOUS = "previous alpha\n"
CHANGED = "changed after the plan\n"


@dataclass(frozen=True)
class Row:
    """A backup's state when the run settles it, and what settling it must leave."""

    retain: bool
    changed: bool = False
    # Whether the copy holds a sourceless .pyc, which its hash leaves out (hashing.left_out).
    left_out: bool = False
    # What goes wrong while settling it: "stat" for a hash that cannot be read, "occupied" for something already at
    # the copy's place under .backups, "hold" for a copy that cannot be renamed to its checking name, as Windows refuses
    # for a folder holding a file another program has open, "hold deletion" for one that cannot then be renamed from
    # its checking name to its deletion name, "remove" for a deletion that fails partway, and "kill" for a process
    # killed partway through the deletion, which the next deployment's recovery meets. "written" and "written pyc"
    # write a file into the copy the moment before its rename, as an editor or Python may; "kill checking" ends the
    # process once the copy is at its checking name, and "kill checking written" writes into it there before the
    # recovery runs; "kill keeping" ends the process as the copy is moved under .backups, after the move is journaled.
    # "kill reserving" and a place, "checking", "deletion", "beside", or "kept", moves as a file system without the
    # C library's no-replace rename does, and ends the process once fsops.move has reserved that place with an empty
    # folder of its own, before its rename.
    fault: str = ""
    # Where the copy ends: "kept" under .backups, "beside" its item, "deleting" for what is left of it at its deletion
    # name, or "deleted".
    ends: str = "kept"
    # The start of each warning settling it gives, in order.
    warnings: tuple[str, ...] = ()


ROWS = {
    "kept unchanged": Row(retain=True),
    "kept changed": Row(retain=True, changed=True),
    "unkept unchanged": Row(retain=False, ends="deleted"),
    "unkept changed": Row(retain=False, changed=True, warnings=("alpha changed after run",)),
    "unkept unreadable": Row(retain=False, fault="stat", warnings=("Could not tell whether alpha's previous copy",)),
    "unkept changed, its place taken": Row(
        retain=False, changed=True, fault="occupied", ends="beside", warnings=("alpha's previous copy is kept at",)
    ),
    "kept, its place taken": Row(
        retain=True, fault="occupied", ends="beside", warnings=("alpha's previous copy is kept at",)
    ),
    "unkept unchanged, holding what its hash leaves out": Row(
        retain=False, left_out=True, warnings=("alpha's previous copy holds local.pyc, which the deployer's",)
    ),
    "unkept unchanged, holding what its hash leaves out, its place taken": Row(
        retain=False, left_out=True, fault="occupied", ends="beside", warnings=("alpha's previous copy is kept at",)
    ),
    "unkept unchanged, held open": Row(
        retain=False, fault="hold", ends="beside", warnings=("alpha's previous copy could not be deleted, so it stays",)
    ),
    "unkept unchanged, deleted partway": Row(
        retain=False,
        fault="remove",
        ends="deleting",
        warnings=("alpha's previous copy could not be deleted, so what is left of it stays",),
    ),
    # The deployer's own deletion, stopped partway, is finished by recovery, never read as a change after the plan.
    "unkept unchanged, killed partway through its deletion": Row(retain=False, fault="kill", ends="deleted"),
    # A copy is deleted only once it is judged again at its checking name, where no writer reaching it by its path can
    # change it: one written into before the rename goes back and is kept, as one changed before the plan read it is.
    "unkept unchanged, written into before its rename": Row(
        retain=False, fault="written", warnings=("alpha changed after run",)
    ),
    "unkept unchanged, given a .pyc before its rename": Row(
        retain=False, fault="written pyc", warnings=("alpha's previous copy holds late.pyc, which the deployer's",)
    ),
    "unkept unchanged, held at its checking name": Row(
        retain=False,
        fault="hold deletion",
        ends="beside",
        warnings=("alpha's previous copy could not be deleted, so it stays",),
    ),
    "unkept unchanged, killed at its checking name": Row(retain=False, fault="kill checking", ends="deleted"),
    "unkept unchanged, killed at its checking name, then written into there": Row(
        retain=False, fault="kill checking written", warnings=("alpha changed after run",)
    ),
    "unkept changed, killed as it is kept": Row(
        retain=False, changed=True, fault="kill keeping", warnings=("alpha changed after run",)
    ),
}


# The rows of a settlement killed between a folder's reservation and its rename, which only macOS and Linux make.
# Recovery removes no empty folder, so each row's `ends` names where the copy itself ends, found by its identity rather
# than by name, `reserved` where the empty folder stays, or "" for one deleted with the rest at a deletion name, and
# `warnings` the start of each warning the recovery after the kill gives, which the dry run's preview gives alike.
RESERVED_ROWS = {
    # The copy stays beside its item, where the run deletes it, unchanged and not kept; the empty folder at its
    # checking name cannot go back beside the item, where the copy stood, so it goes under .backups instead, and the
    # warning says an empty folder was left there, never that a copy was kept.
    "unkept unchanged, killed reserving its checking name": Row(
        retain=False,
        fault="kill reserving checking",
        ends="deleted",
        warnings=(f"An empty folder was left at .backups/{RUN}/alpha, moved there from {CHECKING} since it",),
    ),
    "unkept unchanged, killed reserving its deletion name": Row(
        retain=False, fault="kill reserving deletion", ends="deleted"
    ),
    # Written into the moment before its rename, as "written" is, so it goes back beside its item from its checking
    # name, the reservation the kill comes after: it cannot, so it is kept under .backups from its checking name, and
    # the empty folder beside its item, which cannot follow it there, stays where the second warning names.
    "unkept unchanged, written into, killed reserving its place beside its item": Row(
        retain=False,
        fault="kill reserving beside",
        ends="kept",
        warnings=(
            "A copy of alpha the deployer was checking before deleting it could not go back beside it",
            "An empty folder was left at ",
        ),
    ),
    # The copy cannot move under .backups, where the empty folder stands, so it stays beside its item.
    "kept unchanged, killed reserving its place under .backups": Row(
        retain=True, fault="kill reserving kept", ends="beside", warnings=("alpha's previous copy is kept at",)
    ),
    "unkept changed, killed reserving its place under .backups": Row(
        retain=False,
        changed=True,
        fault="kill reserving kept",
        ends="beside",
        warnings=("alpha's previous copy is kept at",),
    ),
}
# Where each row's empty folder stays: recovery removes it from nowhere.
RESERVED_LEFT = {
    "unkept unchanged, killed reserving its checking name": "kept",
    "unkept unchanged, killed reserving its deletion name": "",
    "unkept unchanged, written into, killed reserving its place beside its item": "beside",
    "kept unchanged, killed reserving its place under .backups": "kept",
    "unkept changed, killed reserving its place under .backups": "kept",
}


class Killed(BaseException):
    """The process ending at a point, which nothing in the deployer catches."""


class SettlementTests(DeployerTestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.transient = self.skills_dir / transient_name("alpha")
        self.deletion = self.skills_dir / deletion_name("alpha")
        self.checking = self.skills_dir / CHECKING
        self.destination = self.skills_dir / ".backups" / RUN / "alpha"

    def backup(self, row: Row) -> dict[str, Any]:
        """The row's transient backup on disk beside the copy the run installed, and the entry the run journaled for
        it."""
        self.write(self.skills_dir / "alpha" / "SKILL.md", "installed alpha\n")
        self.write(self.transient / "SKILL.md", PREVIOUS)
        # A second file, so a deletion stopped after the first leaves part of the copy.
        self.write(self.transient / "notes.md", PREVIOUS)
        if row.left_out:
            (self.transient / "local.pyc").write_bytes(b"\x00user bytecode")
        entry = backup_entry("alpha", hashing.hash_path(self.transient), row.retain, RUN)
        if row.changed:
            self.write(self.transient / "SKILL.md", CHANGED)
        if row.fault == "occupied":
            self.write(self.destination / "SKILL.md", "already there\n")
        return entry

    @contextmanager
    def faulted(self, row: Row) -> Iterator[list[str]]:
        """The row's fault in place, yielding the warnings settling gives."""
        warnings: list[str] = []
        real_remove_file, real_move = fsops.remove_file, fsops.move

        def remove_file(path: Path) -> None:
            # The copy is deleted file by file at its deletion name, SKILL.md before notes.md: part of it goes, then
            # the fault.
            if path == self.deletion / "notes.md":
                if row.fault == "kill":
                    raise Killed
                raise PermissionError(errno.EACCES, "Access is denied", str(path))
            real_remove_file(path)

        def move(source: Path, destination: Path) -> None:
            if row.fault == "hold" and source == self.transient and destination in (self.checking, self.deletion):
                raise PermissionError(errno.EACCES, "Access is denied", str(source))
            if row.fault == "hold deletion" and source == self.checking and destination == self.deletion:
                raise PermissionError(errno.EACCES, "Access is denied", str(source))
            if row.fault == "kill keeping" and destination == self.destination:
                raise Killed
            real_move(source, destination)
            if row.fault.startswith("kill checking") and destination == self.checking:
                raise Killed

        real_left_out = hashing.left_out
        written = ["late.pyc" if row.fault == "written pyc" else "late.md"]

        def left_out(path: Path) -> tuple[str, ...]:
            found = real_left_out(path)
            if path == self.transient and written:
                self.write(path / written.pop(), "written the moment before the rename\n")
            return found

        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(DISK, "warn", side_effect=warnings.append))
            self.killed_reserving(stack, row.fault)
            if row.fault == "stat":
                failure = PermissionError(errno.EACCES, "Access is denied")
                stack.enter_context(mock.patch.object(journal, "backup_unchanged", side_effect=failure))
            if row.fault in ("remove", "kill"):
                stack.enter_context(mock.patch.object(fsops, "remove_file", side_effect=remove_file))
            if row.fault in ("hold", "hold deletion", "kill checking", "kill checking written", "kill keeping"):
                stack.enter_context(mock.patch.object(fsops, "move", side_effect=move))
            if row.fault in ("written", "written pyc", "kill reserving beside"):
                stack.enter_context(mock.patch.object(hashing, "left_out", side_effect=left_out))
            yield warnings

    def killed_reserving(self, stack: ExitStack, fault: str) -> None:
        """For a "kill reserving" fault, move as a file system without the C library's no-replace rename does, so
        fsops.move reserves each folder's destination first, and end the process once it has reserved the place the
        fault names; nothing for any other fault."""
        if not fault.startswith("kill reserving "):
            return
        reserving = {"checking": self.checking, "deletion": self.deletion, "beside": self.transient}
        killed_at = reserving.get(fault.removeprefix("kill reserving "), self.destination)
        real_reserve = fsops.reserve_folder

        def reserve_folder(path: Path) -> None:
            real_reserve(path)
            if path == killed_at:
                raise Killed

        unavailable = OSError(errno.ENOSYS, "no no-replace rename here")
        stack.enter_context(mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=unavailable))
        stack.enter_context(mock.patch.object(fsops, "reserve_folder", side_effect=reserve_folder))

    def journal(self) -> Path:
        """The run's journal, which records each deletion before it, made empty where the row's run has none yet: a
        later settlement of the same run reads what an earlier one recorded."""
        path = self.staging_run(RUN) / "journal.jsonl"
        if not path.exists():
            path.write_bytes(b"")
        return path

    def finalize(self, entry: dict[str, Any]) -> None:
        record = journal.Journal(self.journal(), RUN)
        record.entries.append(cast(journal.BackupEntry, entry))
        pipeline._finalize(cast(Context, SimpleNamespace(paths=self.paths)), record, RUN)

    def recover(self, entry: dict[str, Any]) -> None:
        self.journal()
        self.assertTrue(journal._finish_backup(DISK, self.paths, RUN, cast(journal.BackupEntry, entry)))

    def settled(self, row: Row, settle: Callable[[dict[str, Any]], None]) -> tuple[str, list[str]]:
        """Where the copy the row puts on disk ends once settle runs, and the warnings it gives."""
        entry = self.backup(row)
        try:
            with self.faulted(row) as warnings:
                if row.fault.startswith("kill"):
                    with self.assertRaises(Killed):
                        settle(entry)
                else:
                    settle(entry)
            if row.fault == "kill checking written":
                self.write(self.checking / "late.md", "written at the checking name\n")
            if row.fault.startswith("kill"):
                # The next deployment's recovery meets the run the kill left, as the dry run's preview judged it would.
                preview = PreviewIO()
                foreseen = journal._finish_backup(preview, self.paths, RUN, cast(journal.BackupEntry, entry))
                with self.faulted(Row(retain=row.retain)) as recovered:
                    self.recover(entry)
                self.assertTrue(foreseen)
                self.assertEqual([f"  WARNING: {line}" for line in recovered], preview.lines)
                warnings += recovered
            self.assertFalse(self.checking.exists(), "nothing is left at the checking name")
            if self.transient.exists():
                ends = "beside"
                self.assertEqual(row.left_out, (self.transient / "local.pyc").exists())
            elif self.deletion.exists():
                ends = "deleting"
                self.assertFalse((self.deletion / "SKILL.md").exists())
            elif self.destination.exists() and row.fault != "occupied":
                ends = "kept"
                content = CHANGED if row.changed else PREVIOUS
                self.assertEqual(content, (self.destination / "SKILL.md").read_text(encoding="utf-8"))
                self.assertEqual(row.left_out, (self.destination / "local.pyc").exists())
            else:
                ends = "deleted"
        finally:
            # Each row starts from an empty root, whether or not the one before it held.
            fsops.remove(self.skills_dir)
            fsops.remove(self.staging_run(RUN))
        return ends, warnings

    def test_finalization_and_recovery_settle_each_backup_alike(self) -> None:
        self.assert_settled_alike(ROWS)

    @unittest.skipIf(sys.platform == "win32", "Windows' own rename reserves nothing")
    def test_a_settlement_killed_at_a_reservation_keeps_the_copy_and_its_empty_folder(self) -> None:
        for case, row in RESERVED_ROWS.items():
            for path, settle in (("finalization", self.finalize), ("recovery", self.recover)):
                with self.subTest(case=case, path=path):
                    ends, left, warnings = self.settled_beside_a_reservation(row, settle)
                    self.assertEqual((row.ends, RESERVED_LEFT[case]), (ends, left))
                    self.assertEqual(len(row.warnings), len(warnings), warnings)
                    for start, warning in zip(row.warnings, warnings, strict=True):
                        self.assertTrue(warning.startswith(start), warning)
                        # A warning of what holds no file says so, never that a copy was kept there.
                        if start.startswith("An empty folder"):
                            self.assertTrue(
                                warning.endswith(". It holds no file. If you did not make it, remove it and rerun."),
                                warning,
                            )
                            self.assertNotIn("copy", warning)

    def settled_beside_a_reservation(
        self, row: Row, settle: Callable[[dict[str, Any]], None]
    ) -> tuple[str, str, list[str]]:
        """Kill a settlement at the reservation the row's fault names, then recover it as the next deployment does,
        held to the dry run's preview of that recovery. Returns where the copy ends, found by its identity, where an
        empty folder stays, and the warnings recovery gives."""
        entry = self.backup(row)
        copy = self.transient.stat()
        places = {
            "beside": self.transient,
            "checking": self.checking,
            "deleting": self.deletion,
            "kept": self.destination,
        }
        try:
            with self.faulted(row), self.assertRaises(Killed):
                settle(entry)
            preview = PreviewIO()
            self.assertTrue(journal._finish_backup(preview, self.paths, RUN, cast(journal.BackupEntry, entry)))
            with self.faulted(Row(retain=row.retain)) as warnings:
                self.recover(entry)
            self.assertEqual([f"  WARNING: {line}" for line in warnings], preview.lines)
            ends = [name for name, place in places.items() if place.is_dir() and os.path.samestat(place.stat(), copy)]
            left = [
                name
                for name, place in places.items()
                if name not in ends and place.is_dir() and not any(place.iterdir())
            ]
            self.assertLessEqual(len(ends), 1)
            self.assertLessEqual(len(left), 1)
            return (ends or ["deleted"])[0], (left or [""])[0], warnings
        finally:
            fsops.remove(self.skills_dir)
            fsops.remove(self.staging_run(RUN))

    def assert_settled_alike(self, rows: dict[str, Row]) -> None:
        for case, row in rows.items():
            for path, settle in (("finalization", self.finalize), ("recovery", self.recover)):
                with self.subTest(case=case, path=path):
                    ends, warnings = self.settled(row, settle)
                    self.assertEqual(row.ends, ends)
                    self.assertEqual(len(row.warnings), len(warnings), warnings)
                    for start, warning in zip(row.warnings, warnings, strict=True):
                        self.assertTrue(warning.startswith(start), warning)
                    if row.ends != "kept":
                        # A warning that names .backups as where the copy went names the folder that holds it.
                        self.assertFalse(any("instead of being deleted" in warning for warning in warnings))

    def settled_with_its_place_retaken(self, occupied: bool) -> list[str]:
        """Settle an unkept backup written into the moment before its rename, with its transient backup name taken
        again the moment after, so the copy cannot go back there; with occupied, its place under .backups is taken
        too. Returns the warnings."""
        entry = self.backup(Row(retain=False, fault="occupied" if occupied else ""))
        real_move, real_left_out = fsops.move, hashing.left_out
        pending = [True]

        def left_out(path: Path) -> tuple[str, ...]:
            found = real_left_out(path)
            if path == self.transient and pending:
                pending.clear()
                self.write(path / "late.md", "written the moment before the rename\n")
            return found

        def move(source: Path, destination: Path) -> None:
            real_move(source, destination)
            if (source, destination) == (self.transient, self.checking):
                self.write(self.transient / "SKILL.md", "made there the moment after\n")

        with (
            mock.patch.object(DISK, "warn") as warned,
            mock.patch.object(hashing, "left_out", side_effect=left_out),
            mock.patch.object(fsops, "move", side_effect=move),
        ):
            self.recover(entry)
        return [call.args[0] for call in warned.call_args_list]

    def test_a_changed_copy_that_cannot_go_back_beside_its_item_is_kept_under_backups(self) -> None:
        warnings = self.settled_with_its_place_retaken(occupied=False)
        self.assertEqual(1, len(warnings), warnings)
        self.assertTrue(warnings[0].startswith("alpha changed after run"), warnings)
        self.assertTrue((self.destination / "late.md").is_file())
        self.assertFalse(self.checking.exists())
        self.assertEqual("made there the moment after\n", (self.transient / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_changed_copy_that_can_go_nowhere_stays_at_its_checking_name_and_is_named_there(self) -> None:
        warnings = self.settled_with_its_place_retaken(occupied=True)
        self.assertTrue((self.checking / "late.md").is_file())
        named = [warning for warning in warnings if warning.startswith("alpha's previous copy is kept at")]
        self.assertEqual(1, len(named), warnings)
        self.assertIn(f"/{CHECKING},", named[0].replace("\\", "/"))
        self.assertFalse(any(".deploying-del" in warning for warning in warnings), warnings)

    def left_at_its_checking_name_with_its_place_retaken(self, occupied: bool) -> list[str]:
        """Settle an unkept backup a killed attempt left at its checking name, with its transient backup name taken
        since, so it cannot go back there; with occupied, its place under .backups is taken too. Returns the
        warnings."""
        entry = self.backup(Row(retain=False, fault="occupied" if occupied else ""))
        fsops.move(self.transient, self.checking)
        self.write(self.transient / "SKILL.md", "made there after the kill\n")
        with mock.patch.object(DISK, "warn") as warned:
            self.recover(entry)
        return [call.args[0] for call in warned.call_args_list]

    def test_a_copy_left_at_its_checking_name_that_cannot_go_back_is_kept_under_backups(self) -> None:
        warnings = self.left_at_its_checking_name_with_its_place_retaken(occupied=False)
        self.assertEqual(PREVIOUS, (self.destination / "notes.md").read_text(encoding="utf-8"))
        self.assertFalse(self.checking.exists())
        self.assertEqual("made there after the kill\n", (self.transient / "SKILL.md").read_text(encoding="utf-8"))
        settled = [warning for warning in warnings if warning.startswith("A copy of alpha the deployer was checking")]
        self.assertEqual(1, len(settled), warnings)
        self.assertTrue(settled[0].endswith(f". It was kept at .backups/{RUN}/alpha."), settled)
        self.assertFalse(any(".deploying-del" in warning for warning in warnings), warnings)

    def test_a_committed_run_journals_the_move_of_a_copy_kept_from_its_checking_name(self) -> None:
        # The deployment's before_move journals a move under .backups before it happens, so a kill right after it
        # leaves a run whose recovery finds the copy there; the copy kept from its checking name is no exception.
        entry = self.backup(Row(retain=False))
        fsops.move(self.transient, self.checking)
        self.write(self.transient / "SKILL.md", "made there after the kill\n")
        before_move = mock.Mock()
        real_move = fsops.move
        # The move back is refused with an error of the test's own, so the reason the warning names is the one raised
        # whatever text the platform gives a name that is taken.
        refusal = FileExistsError(errno.EEXIST, "Something stands there", str(self.transient))

        def move(source: Path, destination: Path) -> None:
            if (source, destination) == (self.checking, self.transient):
                raise refusal
            real_move(source, destination)

        with mock.patch.object(DISK, "warn") as warned, mock.patch.object(fsops, "move", side_effect=move):
            journal.finish_backup(DISK, self.paths, RUN, cast(journal.BackupEntry, entry), before_move)
        before_move.assert_called_once_with()
        self.assertEqual(PREVIOUS, (self.destination / "notes.md").read_text(encoding="utf-8"))
        settled = [
            call.args[0]
            for call in warned.call_args_list
            if call.args[0].startswith("A copy of alpha the deployer was checking")
        ]
        self.assertEqual(1, len(settled), warned.call_args_list)
        self.assertEqual(
            "A copy of alpha the deployer was checking before deleting it could not go back beside it: "
            f"{refusal.strerror}. It was kept at .backups/{RUN}/alpha.",
            settled[0],
        )

    def test_a_copy_left_at_its_checking_name_that_can_go_nowhere_stays_there_and_is_named_there(self) -> None:
        warnings = self.left_at_its_checking_name_with_its_place_retaken(occupied=True)
        self.assertEqual(PREVIOUS, (self.checking / "notes.md").read_text(encoding="utf-8"))
        self.assertEqual("already there\n", (self.destination / "SKILL.md").read_text(encoding="utf-8"))
        named = [warning for warning in warnings if f"/{CHECKING}," in warning.replace("\\", "/")]
        self.assertEqual(1, len(named), warnings)
        self.assertTrue(named[0].startswith("alpha's previous copy is kept at"), named)
        self.assertFalse(any(".deploying-del" in warning for warning in warnings), warnings)

    def settled_with(self, *patches: contextlib.AbstractContextManager[object]) -> list[str]:
        """Settle an unchanged unkept backup by recovery with patches in place. Returns the warnings."""
        entry = self.backup(Row(retain=False))
        with ExitStack() as stack:
            warned = stack.enter_context(mock.patch.object(DISK, "warn"))
            for patch in patches:
                stack.enter_context(patch)
            self.recover(entry)
        return [call.args[0] for call in warned.call_args_list]

    def at_checking(self, function: Callable[..., Any], error: BaseException) -> Callable[..., Any]:
        """function, raising error when its first argument is the checking name."""

        def fail(path: Path, *rest: Any) -> Any:
            if path == self.checking:
                raise error
            return function(path, *rest)

        return fail

    def test_a_copy_whose_look_at_its_checking_name_fails_is_put_back_and_kept_with_the_reason(self) -> None:
        for name, patch in (
            (
                "OSError",
                mock.patch.object(
                    hashing,
                    "left_out",
                    side_effect=self.at_checking(hashing.left_out, PermissionError(13, "Access is denied")),
                ),
            ),
            (
                "DeployError",
                mock.patch.object(
                    hashing,
                    "file_digests",
                    side_effect=self.at_checking(hashing.file_digests, DeployError("ERROR: Cannot hash alpha")),
                ),
            ),
            (
                "OSError with no strerror",
                mock.patch.object(
                    hashing,
                    "left_out",
                    side_effect=self.at_checking(hashing.left_out, OSError("cannot list alpha")),
                ),
            ),
        ):
            with self.subTest(error=name):
                try:
                    warnings = self.settled_with(patch)
                    reason = {
                        "OSError": "Access is denied",
                        "DeployError": "Cannot hash alpha",
                        "OSError with no strerror": "cannot list alpha",
                    }[name]
                    self.assertEqual(
                        [
                            f"Could not tell whether alpha's previous copy changed after run {RUN} planned it "
                            f"({reason}), so it was kept at .backups/{RUN}/alpha."
                        ],
                        warnings,
                    )
                    self.assertEqual(PREVIOUS, (self.destination / "notes.md").read_text(encoding="utf-8"))
                    self.assertFalse(self.checking.exists())
                    self.assertFalse(self.transient.exists())
                finally:
                    fsops.remove(self.skills_dir)

    def test_a_proven_copy_that_can_go_to_no_deletion_name_and_not_back_stays_at_its_checking_name(self) -> None:
        real_move = fsops.move
        warnings = self.settled_with(
            mock.patch.object(
                fsops, "move", side_effect=self.at_checking(real_move, PermissionError(13, "Access is denied"))
            )
        )
        self.assertEqual(PREVIOUS, (self.checking / "notes.md").read_text(encoding="utf-8"))
        self.assertFalse(self.transient.exists())
        self.assertEqual(1, len(warnings), warnings)
        self.assertTrue(
            warnings[0]
            .replace("\\", "/")
            .startswith(f"alpha's previous copy could not be deleted, so it stays at {self.checking.as_posix()}: "),
            warnings,
        )
        self.assertNotIn(".deploying-del", warnings[0])
        self.assertIn(f"{self.checking.name}: Access is denied. Delete it once nothing holds it open.", warnings[0])

    def test_a_checking_name_whose_stat_fails_is_named_and_fails_no_committed_run(self) -> None:
        real_is_occupied = file_presence.is_occupied
        warnings = self.settled_with(
            mock.patch.object(
                file_presence,
                "is_occupied",
                side_effect=self.at_checking(real_is_occupied, PermissionError(13, "Access is denied")),
            )
        )
        named = [warning for warning in warnings if warning.startswith("Could not tell whether a copy of alpha")]
        self.assertEqual(1, len(named), warnings)
        self.assertIn(f"{self.checking.as_posix()}: Access is denied.", named[0].replace("\\", "/"))

    def test_a_retry_after_either_path_moved_the_copy_completes_with_no_warning(self) -> None:
        # Recovery repeats safely: an attempt stopped after the move, before the journal was cleared, is retried by
        # recovery over the copy already under .backups, whatever its content.
        for case, row in ROWS.items():
            if row.ends != "kept" or row.fault:
                continue
            for path, settle in (("finalization", self.finalize), ("recovery", self.recover)):
                with self.subTest(case=case, path=path):
                    entry = self.backup(row)
                    try:
                        with self.faulted(row):
                            settle(entry)
                        with self.faulted(row) as warnings:
                            self.recover(entry)
                        self.assertEqual([], warnings)
                        self.assertTrue(self.destination.is_dir())
                    finally:
                        # Each row starts from an empty root, whether or not the one before it held.
                        fsops.remove(self.skills_dir)
                        fsops.remove(self.staging_run(RUN))

    def test_a_retry_after_a_deletion_stopped_partway_finishes_it_with_no_warning(self) -> None:
        # What a failed deletion leaves at the deletion name is the deployer's own: a later recovery of the run deletes
        # it, as it does what a kill left there.
        for case, row in ROWS.items():
            if row.ends != "deleting":
                continue
            for path, settle in (("finalization", self.finalize), ("recovery", self.recover)):
                with self.subTest(case=case, path=path):
                    entry = self.backup(row)
                    try:
                        with self.faulted(row):
                            settle(entry)
                        self.assertTrue(self.deletion.is_dir())
                        with self.faulted(Row(retain=row.retain)) as warnings:
                            self.recover(entry)
                        self.assertEqual([], warnings)
                        self.assertEqual(["alpha"], sorted(child.name for child in self.skills_dir.iterdir()))
                    finally:
                        # Each row starts from an empty root, whether or not the one before it held.
                        fsops.remove(self.skills_dir)
                        fsops.remove(self.staging_run(RUN))

    @unittest.skipIf(sys.platform == "win32", "Windows' own rename reserves nothing, so no reservation stands beside")
    def test_an_empty_copy_beside_an_empty_reservation_is_kept(self) -> None:
        # A backup of an item the user emptied is an empty folder. A kill at its put-back from the checking name
        # leaves it there and the move's empty reservation at the transient name: nothing tells the two apart, and
        # recovery removes neither, so the copy itself is kept. Only macOS and Linux reserve, so only they reach this.
        for retain in (True, False):
            with self.subTest(retain=retain):
                self.checking.mkdir(parents=True)
                self.write(self.skills_dir / "alpha" / "SKILL.md", "installed alpha\n")
                entry = backup_entry("alpha", hashing.hash_path(self.checking), retain, RUN)
                self.transient.mkdir()
                copy = self.checking.stat()
                preview = PreviewIO()
                journal._finish_backup(preview, self.paths, RUN, cast(journal.BackupEntry, entry))
                warnings: list[str] = []
                with mock.patch.object(DISK, "warn", side_effect=warnings.append):
                    self.recover(entry)
                self.assertEqual([f"  WARNING: {line}" for line in warnings], preview.lines)
                kept = [
                    path
                    for path in (self.checking, self.transient, self.destination)
                    if path.is_dir() and os.path.samestat(path.stat(), copy)
                ]
                self.assertEqual(1, len(kept), "the copy itself is kept")
                fsops.remove(self.skills_dir)
                fsops.remove(self.staging_run(RUN))

    def test_a_retry_refuses_what_stands_in_for_the_kept_copy(self) -> None:
        # A kept copy is kept whatever its content, but only the copy the run moved: a link, a link above it, or an item
        # of another kind than the one the run replaced stops recovery, as a missing copy does.
        outside = self.root / "outside"

        def junction() -> None:
            self.write(outside / "unrelated" / "SKILL.md", "unrelated\n")
            self.destination.parent.mkdir(parents=True)
            make_directory_link(self.destination, outside / "unrelated")

        def run_folder_junction() -> None:
            self.write(outside / "run" / "alpha" / "SKILL.md", "unrelated\n")
            self.destination.parent.parent.mkdir(parents=True)
            make_directory_link(self.destination.parent, outside / "run")

        def file_for_a_folder() -> None:
            self.write(self.destination, "a file where a folder was kept\n")

        def folder_for_a_file() -> None:
            fsops.remove(self.skills_dir / "alpha")
            self.write(self.skills_dir / "alpha", "an installed file\n")
            self.write(self.destination / "SKILL.md", "a folder where a file was kept\n")

        def neither_file_nor_folder() -> None:
            self.write(self.destination, "read as a device or a pipe\n")

        real_is_present = file_presence.is_present

        def is_present(path: Path, *rest: Any, **options: Any) -> bool:
            # A device or a pipe, which no fixture makes on every platform, reads as neither a file nor a folder.
            if path == self.destination:
                raise file_presence.NotAFile(path)
            return real_is_present(path, *rest, **options)

        something_else = mock.patch.object(file_presence, "is_present", side_effect=is_present)
        cases = {
            "a junction in its place": (junction, "is a symlink or junction", None),
            "its run folder a junction": (run_folder_junction, "sits under a symlink or junction", None),
            "a file for a folder": (file_for_a_folder, "is a file, not a folder as alpha is", None),
            "a folder for a file": (folder_for_a_file, "is a folder, not a file as alpha is", None),
            "neither a file nor a folder": (neither_file_nor_folder, "is something else, not a folder", something_else),
        }
        for case, (stand_in, says, reads) in cases.items():
            with self.subTest(case=case):
                entry = self.backup(ROWS["kept unchanged"])
                try:
                    fsops.remove(self.transient)
                    stand_in()
                    with self.faulted(ROWS["kept unchanged"]) as warnings, reads or contextlib.nullcontext():
                        reconciled = journal._finish_backup(DISK, self.paths, RUN, cast(journal.BackupEntry, entry))
                    self.assertFalse(reconciled)
                    self.assertEqual(1, len(warnings), warnings)
                    self.assertIn(says, warnings[0])
                    self.assertIn(f"The kept backup of alpha at .backups/{RUN}/alpha ", warnings[0])
                finally:
                    fsops.remove(self.skills_dir)
                    fsops.remove(outside)


# Each stop recovery makes, by the text of the WARNING or the ERROR line it prints before it answers False, or, for a
# DeployError it reports, by the function that reports it, mapped to the words "When recovery fails" in
# docs/recovery.md names it by. A stop added without its row fails the test below.
KEPT_STAND_IN = (
    "what stands where a copy was kept in `.backups/<run-id>/` is a link, sits under one, or is not the kind of item "
    "the run replaced"
)
STOPS = {
    "Installed destination missing for {}": "an item changed or went missing after the run installed it",
    "Installed {} hash mismatch (expected {}, got {})": "an item changed or went missing after the run installed it",
    "Unexpected state for {} during rollback": "an item changed or went missing after the run installed it",
    "Cannot rollback install of {} (hash mismatch)": "an item changed or went missing after the run installed it",
    "Cannot rollback install of {}: it holds {}, which the deployer's comparison leaves out": (
        "an item the run installed holds a file the comparison leaves out"
    ),
    "Cannot find backup for {}": "a backup is missing",
    "Both {} and backup are missing during rollback": "a backup is missing",
    "The kept backup of {} at {} sits under a symlink or junction, so it is not the copy run {} kept": KEPT_STAND_IN,
    "The kept backup of {} at {} is a symlink or junction, so it is not the copy run {} kept": KEPT_STAND_IN,
    "The kept backup of {} at {} is {}, not {} as {} is, so it is not the copy run {} kept": KEPT_STAND_IN,
    "Backup hash mismatch for {} during rollback": "a backup changed before a rollback could put it back",
    # Both an item and its .deploying-bak, and both an item and its checking name, give this one line.
    "Both {} and {} exist during rollback": (
        "an item and its `.deploying-bak` or its `.<name>.deploying-chk` both exist"
    ),
    "Cannot restore {} while {} exists during rollback": (
        "a rollback would put a backup back while a copy the deployer was checking stands beside its item"
    ),
    # _undo_preserve reports the DeployError prepare_backup_destination raises.
    "_report in _undo_preserve": "the `.backups` path a rollback moves a kept copy back from is unusable",
    # _guarded reports each failure a step of recovery meets that a retry would meet again.
    "_report in _guarded": "`ERROR: Recovery of run <run-id> failed at <path>`",
    # Recovery of a committed run stops after the WARNING lines of the installs it could not verify.
    "ERROR: Install verification failed. Retaining all backups and journal.": (
        "an item changed or went missing after the run installed it"
    ),
    "ERROR: Staging run is a symlink or junction and was not replayed: {}": (
        "`ERROR: Staging run is a symlink or junction and was not replayed`"
    ),
    "ERROR: The manifest is missing or cannot be read, so recovery cannot tell whether run {} was committed.": (
        "when the manifest is missing or cannot be read, that this cannot be told"
    ),
    "ERROR: Recovery has unreconciled entries. Journal retained at: {}": (
        "prints a `WARNING` line for each item it could not reconcile"
    ),
    "ERROR: Malformed journal entry in run {}: {}": "`Malformed journal entry`",
    "ERROR: Journal validation failed. Retaining {} for manual inspection.": "`Malformed journal entry`",
    "ERROR: Run {}'s journal is not a file. Retaining {} for manual inspection.": "`journal is not a file`",
    "ERROR: Cannot list the staging runs in {}: {}": "`ERROR: Cannot list the staging runs in <path>`",
}


def _text(node: ast.expr) -> str:
    """A warning's text with each value it formats in as {}."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    assert isinstance(node, ast.JoinedStr), ast.dump(node)
    return "".join(_text(part) if isinstance(part, ast.Constant) else "{}" for part in node.values)


# The words a line recovery prints itself opens with when it reports a stop.
STOP_PREFIXES = ("ERROR:", "WARNING:")


def recovery_stops(source: str | None = None) -> set[str]:
    """Each stop in journal.py, or in the source given, that a block answers False to: each call in the run of calls
    just before the block's `return False` that reports one: a recovery step's io.warn by its text, its io.report of
    a list of lines by its first line, an ERROR or WARNING one, without its indentation, as a print of such a line is
    named, and a _report, which prints a DeployError's own lines, by the function that holds it. A call between them
    that reports nothing, such as one printing the manual steps, is passed over."""
    if source is None:
        source = (REPOSITORY_ROOT / "deployer" / "journal.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    # Each statement by the innermost function that holds it; ast.walk visits an outer function before an inner one.
    holder: dict[int, str] = {}
    for function in ast.walk(tree):
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for node in ast.walk(function):
                holder[id(node)] = function.name
    found = set()
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(node, field, None)
            if not isinstance(block, list) or not block:
                continue
            last = block[-1]
            if not (
                isinstance(last, ast.Return) and isinstance(last.value, ast.Constant) and last.value.value is False
            ):
                continue
            for statement in reversed(block[:-1]):
                call = statement.value if isinstance(statement, ast.Expr) else None
                if not isinstance(call, ast.Call):
                    break
                stop = _stop(call, holder.get(id(statement), "<module>"))
                if stop is not None:
                    found.add(stop)
    return found


def _stop(call: ast.Call, function: str) -> str | None:
    """The stop a call reports, as recovery_stops names it, or None when it reports none."""
    if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
        if call.func.attr == "warn":
            return _text(call.args[0])
        lines = call.args[0] if call.func.attr == "report" and call.args else None
        if isinstance(lines, ast.List) and lines.elts and isinstance(lines.elts[0], (ast.Constant, ast.JoinedStr)):
            text = _text(lines.elts[0]).strip()
            return text if text.startswith(STOP_PREFIXES) else None
        return None
    if not isinstance(call.func, ast.Name):
        return None
    if call.func.id == "_report":
        return f"_report in {function}"
    if call.func.id == "print" and call.args and isinstance(call.args[0], (ast.Constant, ast.JoinedStr)):
        text = _text(call.args[0]).strip()
        return text if text.startswith(STOP_PREFIXES) else None
    return None


class RecoveryStopsTests(DeployerTestCase):
    def test_when_recovery_fails_names_every_stop_recovery_makes(self) -> None:
        self.assertEqual(set(STOPS), recovery_stops())
        guide = (REPOSITORY_ROOT / "docs" / "recovery.md").read_text(encoding="utf-8")
        section = markdown_section(guide, "## When recovery fails")
        assert section is not None
        for warning, named in STOPS.items():
            with self.subTest(warning=warning):
                self.assertIn(named, section)

    def test_each_stop_is_found_by_its_line_or_by_the_function_that_reports_it(self) -> None:
        source = (
            "import sys\n"
            "def first(io, item):\n"
            "    io.warn(f'Cannot read {item}')\n"
            "    return False\n"
            "def second():\n"
            "    print('  ERROR: Staging is a link', file=sys.stderr)\n"
            "    return False\n"
            "def third():\n"
            "    try:\n"
            "        step()\n"
            "    except DeployError as exc:\n"
            "        _report(io, exc)\n"
            "        return False\n"
            "def fourth():\n"
            "    def inner():\n"
            "        _report(error)\n"
            "        return False\n"
            "    print('Recovering')\n"
            "    io.warn('Carrying on')\n"
            "    return True\n"
            "def fifth(run):\n"
            "    if ready:\n"
            "        return True\n"
            "    else:\n"
            "        print(f'  ERROR: Run {run} failed', file=sys.stderr)\n"
            "        print(f'  {see_recovery()}', file=sys.stderr)\n"
            "        _print_manual_steps(run)\n"
            "        return False\n"
            "def sixth():\n"
            "    io.warn('Before the assignment')\n"
            "    done = False\n"
            "    return False\n"
            "def seventh():\n"
            "    io.report(['  ERROR: Verification failed.'])\n"
            "    return False\n"
            "def eighth():\n"
            "    io.report(['  Checked.'])\n"
            "    return False\n"
        )
        self.assertEqual(
            recovery_stops(source),
            {
                "Cannot read {}",
                "ERROR: Staging is a link",
                "_report in third",
                "_report in inner",
                "ERROR: Run {} failed",
                "ERROR: Verification failed.",
            },
        )
