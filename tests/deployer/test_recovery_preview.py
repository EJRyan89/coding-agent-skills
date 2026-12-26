"""The dry run judges each pending run by recovery's own steps, run against an overlay that never writes."""

from __future__ import annotations

import contextlib
import errno
import importlib
import inspect
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NoReturn, override
from unittest import mock

import file_presence
import path_keys
from harness import backup_entry, install_entry, make_directory_link, tree_state
from test_path_keys import comparing_paths_as_windows
from test_recovery_migration import RecoveryTestCase
from test_write_access import DENIABLE, FOLDERS_DENIABLE, read_only

from deployer import fsops, hashing, journal, lock, platform_support
from deployer.errors import DeployError, see_recovery
from deployer.recovery_io import DISK, PreviewIO, RecoveryIO

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation"))
from fsops_platform import FILESYSTEM_WRITES

STUCK = "cannot be recovered automatically"
UNVERIFIED = "  ERROR: Install verification failed. Retaining all backups and journal."
STOPS_HERE = "The dry run stops here: recovery changes what is installed, so a preview before it would be wrong."


def stuck_line(run_id: str) -> str:
    return f"ERROR: Run {run_id} {STUCK}; the next deployment will stop until it is reconciled by hand."


def lead_line(run_id: str) -> str:
    """The line that names a refused run before the lines its recovery will print."""
    return f"Recovery of run {run_id} would stop:"


def warnings(output: str) -> list[str]:
    """The WARNING lines recovery prints, in order."""
    return [line for line in output.splitlines() if line.startswith("  WARNING: ")]


class Wrote(BaseException):
    """A write the preview made, which nothing in the deployer catches, so no step can read it as a failed write."""


def _refusing(name: str) -> Callable[..., NoReturn]:
    def refuse(*arguments: object, **options: object) -> NoReturn:
        raise Wrote(name)

    return refuse


@contextlib.contextmanager
def refusing_every_write() -> Iterator[None]:
    """Replace every write validation's write policy names, and every function fsops defines, with one that raises.

    Every module is imported before anything is replaced, since one, such as logging.handlers, may build on a name
    another replacement takes."""
    targets: list[tuple[object, str, str]] = [
        (Path, method, f"Path.{method}") for method in sorted(FILESYSTEM_WRITES["method"]) if hasattr(Path, method)
    ]
    for qualified in sorted(FILESYSTEM_WRITES["qualified"]):
        module_name, _, name = qualified.rpartition(".")
        module = importlib.import_module(module_name)
        if hasattr(module, name):
            targets.append((module, name, qualified))
    targets += [
        (fsops, name, f"fsops.{name}")
        for name, function in inspect.getmembers(fsops, inspect.isfunction)
        if function.__module__ == fsops.__name__
    ]
    with contextlib.ExitStack() as stack:
        for owner, name, label in targets:
            stack.enter_context(mock.patch.object(owner, name, _refusing(label)))
        yield


class PendingRunPreviewTests(RecoveryTestCase):
    """Each refused form is a state the dry run promised to recover on main while the deployment's recovery refused
    it; each recoverable one is announced and recovered. Every deployment here is also held to the preview by
    RecoveryTestCase."""

    RUN = "20260101-000000-held"

    def uncommitted_replacement(self, content: str = "installed by the interrupted run\n") -> tuple[Path, str, str]:
        """An uncommitted run that replaced alpha: the copy it replaced moved beside it, and its own copy installed.
        Returns the journal, the replaced copy's hash, and the installed copy's."""
        self.deployed(("alpha", "Alpha content"))
        alpha = self.skills_dir / "alpha"
        replaced = hashing.hash_path(alpha)
        alpha.rename(self.skills_dir / "alpha.deploying-bak")
        self.write(alpha / "SKILL.md", content)
        installed = hashing.hash_path(alpha)
        journal_file = self.write_journal(self.RUN, backup_entry("alpha", replaced), install_entry("alpha", installed))
        return journal_file, replaced, installed

    def committed_replacement(self, retain: bool) -> None:
        """A committed run that replaced alpha and stopped before finalization settled the copy it replaced, which
        it keeps under .backups when retain, and deletes otherwise."""
        self.deployed(("alpha", "Alpha content"))
        self.RUN = self.manifest()["last_run_id"]
        installed = hashing.hash_path(self.skills_dir / "alpha")
        self.write(self.skills_dir / "alpha.deploying-bak" / "SKILL.md", "the replaced copy\n")
        replaced = hashing.hash_path(self.skills_dir / "alpha.deploying-bak")
        self.write_journal(
            self.RUN,
            backup_entry("alpha", replaced, retain=retain, run_id=self.RUN if retain else ""),
            install_entry("alpha", installed),
        )

    def assert_previewed_writing_nothing(self) -> list[journal.PendingRun]:
        """The preview's answer, the same while every write raises, with the home unchanged."""
        before = tree_state(self.home)
        judged = journal.pending_runs(self.paths)
        with refusing_every_write():
            self.assertEqual(judged, journal.pending_runs(self.paths))
        self.assertEqual(before, tree_state(self.home))
        return judged

    def assert_dry_run_refuses(self, output: str, run_id: str, *lines: str) -> None:
        """The dry run's refusal of a run, the last it refuses: a lead line naming the run, the lines its recovery will
        print, then the run's ERROR line, followed at once by its steps."""
        error = stuck_line(run_id)
        self.assert_refusal(output, error, STOPS_HERE, see_recovery("When recovery fails"))
        printed = output.splitlines()
        at = printed.index(error)
        self.assertEqual([lead_line(run_id), *lines], printed[at - len(lines) - 1 : at])

    def assert_preview_and_recovery_refuse(self, warning: str, *, unverified: bool = False) -> None:
        """The dry run refuses the run with recovery's own warning, and the deployment's recovery refuses it with the
        same line, saying an install failed verification only for a committed run whose install did."""
        [judged] = self.assert_previewed_writing_nothing()
        self.assertFalse(judged.recoverable)
        self.assertIn(f"  WARNING: {warning}", judged.lines)
        preview = self.deploy_fails("--all", "--dry-run", pattern=STUCK)
        self.assert_dry_run_refuses(preview.output, self.RUN, *judged.lines)
        self.assertNotIn("Pending recovery", preview.output)
        result = self.deploy_fails("--all", pattern="Recovery failed", changes_home="recovery acts before it stops")
        self.assert_lines(result.output, f"  WARNING: {warning}")
        self.assertEqual(warnings(result.output), warnings(preview.output))
        self.assertEqual(unverified, UNVERIFIED in result.output.splitlines())
        self.assertNotIn(UNVERIFIED.strip(), preview.output)

    def assert_announced_and_recovered(self) -> str:
        """The dry run announces the run, and the deployment recovers it; returns the deployment's output."""
        [judged] = self.assert_previewed_writing_nothing()
        self.assertEqual(journal.PendingRun(self.RUN, recoverable=True), judged)
        preview = self.deploy_ok("--all", "--dry-run")
        self.assertIn(f"Pending recovery: the next deployment will recover run {self.RUN}.", preview.output)
        result = self.deploy_ok("--all")
        self.assert_lines(result.output, "  Recovery complete.")
        self.assertFalse((self.paths.staging_root / self.RUN).exists())
        return result.output

    def test_a_committed_run_whose_installed_copy_is_gone_is_refused_by_the_dry_run(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        self.RUN = self.manifest()["last_run_id"]
        alpha = self.skills_dir / "alpha"
        installed = hashing.hash_path(alpha)
        shutil.rmtree(alpha)
        self.write_journal(self.RUN, install_entry("alpha", installed))
        self.assert_preview_and_recovery_refuse("Installed destination missing for alpha", unverified=True)

    def test_an_uncommitted_run_whose_installed_copy_matches_nothing_is_refused_by_the_dry_run(self) -> None:
        _, replaced, _ = self.uncommitted_replacement()
        self.write_journal(self.RUN, backup_entry("alpha", replaced), install_entry("alpha", "sha256:" + "1" * 64))
        self.assert_preview_and_recovery_refuse("Cannot rollback install of alpha (hash mismatch)")

    def test_a_rollback_whose_install_is_undone_before_its_backup_is_found_missing_is_refused(self) -> None:
        # The install's undo succeeds and changes the tree, and only the step after it refuses: a preview that judged
        # each step against the tree as it stands, or only each item's first step, would promise recovery here.
        self.uncommitted_replacement()
        shutil.rmtree(self.skills_dir / "alpha.deploying-bak")
        self.assert_preview_and_recovery_refuse("Both alpha and backup are missing during rollback")

    def test_a_rollback_whose_backup_step_reads_what_the_undone_install_left_is_announced_and_recovered(self) -> None:
        # The backup's step finds alpha free only because the install's undo deleted it first.
        self.uncommitted_replacement()
        self.assert_announced_and_recovered()
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())

    def test_a_committed_run_whose_kept_copy_goes_to_a_backups_folder_the_preview_makes_is_recovered(self) -> None:
        # The preview makes .backups/<run-id> and moves the copy into it, in memory only.
        self.committed_replacement(retain=True)
        self.assertFalse((self.skills_dir / ".backups").exists())
        output = self.assert_announced_and_recovered()
        self.assert_lines(output, f"  Preserved backup: alpha -> .backups/{self.RUN}/alpha")
        kept = self.skills_dir / ".backups" / self.RUN / "alpha" / "SKILL.md"
        self.assertEqual("the replaced copy\n", kept.read_text(encoding="utf-8"))

    def test_a_committed_run_whose_unkept_copy_is_deleted_under_its_checking_and_deletion_names_is_recovered(
        self,
    ) -> None:
        # The preview moves the copy to its checking name, judges it there, and deletes it under a deletion name.
        self.committed_replacement(retain=False)
        self.assert_announced_and_recovered()
        # Nothing is left beside alpha: no copy at its transient, checking, or deletion name, and nothing kept.
        self.assertEqual([".deploy-manifest.json", "alpha"], sorted(path.name for path in self.skills_dir.iterdir()))

    def test_a_later_run_is_judged_on_the_tree_the_earlier_runs_recovery_leaves(self) -> None:
        # Recovery visits the runs by name, and one preview serves them all, as one recovery does: the earlier run's
        # rollback deletes the alpha it installed, so the committed run after it finds its alpha gone. A preview that
        # judged each run on the tree as it stands would promise both.
        self.deployed(("alpha", "Alpha content"))
        committed = self.manifest()["last_run_id"]
        earlier = "20260101-000000-aaaa"
        self.assertLess(earlier, committed)
        installed = hashing.hash_path(self.skills_dir / "alpha")
        self.write_journal(earlier, install_entry("alpha", installed))
        self.write_journal(committed, install_entry("alpha", installed))
        self.assertEqual(
            [
                journal.PendingRun(earlier, recoverable=True),
                journal.PendingRun(
                    committed,
                    recoverable=False,
                    # Recovery says it retains every backup and the journal; a dry run retains nothing, so it does not.
                    lines=("  WARNING: Installed destination missing for alpha",),
                ),
            ],
            self.assert_previewed_writing_nothing(),
        )
        preview = self.deploy_fails("--all", "--dry-run", pattern=STUCK)
        self.assert_lines(preview.output, f"Pending recovery: the next deployment will recover run {earlier}.")
        self.assert_dry_run_refuses(preview.output, committed, "  WARNING: Installed destination missing for alpha")
        result = self.deploy_fails("--all", pattern="Recovery failed", changes_home="recovery acts before it stops")
        self.assert_lines(
            result.output,
            "  WARNING: Installed destination missing for alpha",
            UNVERIFIED,
        )
        self.assertEqual(warnings(result.output), warnings(preview.output))

    def test_each_refused_run_s_lines_stand_under_its_own_lead_line_and_a_run_refused_at_its_journal_has_none(
        self,
    ) -> None:
        # Two runs whose installed copies match nothing, then a run whose journal does not parse, which recovery
        # refuses before any step, so it has no lines: none of the run before it may read as its.
        self.deployed(("alpha", "Alpha content"), ("beta", "Beta content"))
        first, second, unread = "20260101-000000-aaaa", "20260101-000000-bbbb", "20260101-000000-cccc"
        mismatch = "sha256:" + "1" * 64
        self.write_journal(first, install_entry("alpha", mismatch))
        self.write_journal(second, install_entry("beta", mismatch))
        self.write(self.staging_run(unread) / "journal.jsonl", '{"op":"install","item":"alpha"\n')
        judged = self.assert_previewed_writing_nothing()
        self.assertEqual([first, second, unread], [run.run_id for run in judged])
        self.assertEqual([False, False, False], [run.recoverable for run in judged])
        self.assertEqual((), judged[2].lines)
        preview = self.deploy_fails("--all", "--dry-run", pattern=STUCK)
        printed = preview.output.splitlines()
        start = printed.index(lead_line(first))
        self.assertEqual(
            [
                lead_line(first),
                *judged[0].lines,
                stuck_line(first),
                lead_line(second),
                *judged[1].lines,
                stuck_line(second),
                stuck_line(unread),
                STOPS_HERE,
                see_recovery("When recovery fails"),
            ],
            printed[start : start + len(judged[0].lines) + len(judged[1].lines) + 7],
        )
        self.assertIn("  WARNING: Cannot rollback install of alpha (hash mismatch)", judged[0].lines)
        self.assertIn("  WARNING: Cannot rollback install of beta (hash mismatch)", judged[1].lines)
        # Each run carries only the lines its own recovery prints, never those of the runs before it.
        self.assertNotIn("  WARNING: Cannot rollback install of alpha (hash mismatch)", judged[1].lines)

    def test_a_journal_whose_lines_end_in_carriage_returns_around_a_blank_line_is_read_as_its_newline_form(
        self,
    ) -> None:
        # No deployer write makes either form: a carriage return ends a line as a newline does, and a blank line records
        # nothing, so each record is read whole and recovered as the newline form would be.
        journal_file, _, _ = self.uncommitted_replacement()
        records = journal_file.read_bytes().splitlines()
        journal_file.write_bytes(b"\r\n\r\n".join(records) + b"\r\n")
        self.assertEqual(2, len(journal._read_entries(journal_file, self.RUN).entries))
        self.assert_announced_and_recovered()
        self.assertIn("Alpha content", self.skill_text("alpha"))

    def test_a_journal_of_blank_lines_alone_records_no_change_and_its_run_is_cleared(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        self.write(self.staging_run(self.RUN) / "journal.jsonl", "\n\n")
        self.assertEqual([], self.assert_previewed_writing_nothing())
        self.deploy_ok("--all")
        self.assertFalse((self.paths.staging_root / self.RUN).exists())

    def test_a_cut_last_line_that_ends_in_a_carriage_return_is_refused_as_malformed_rather_than_dropped(self) -> None:
        # The stated limit in docs/recovery.md: the carriage return ends the cut line, so it is no unterminated last
        # line to drop, and recovery stops on it as on any malformed line, keeping the journal.
        journal_file, _, _ = self.uncommitted_replacement()
        cut = '{"op":"install","item":"beta"'
        journal_file.write_bytes(journal_file.read_bytes() + cut.encode() + b"\r")
        [judged] = self.assert_previewed_writing_nothing()
        self.assertEqual(journal.PendingRun(self.RUN, recoverable=False), judged)
        self.deploy_fails("--all", "--dry-run", pattern=STUCK)
        result = self.deploy_fails("--all", pattern="Malformed journal entry")
        self.assert_lines(result.output, f"  ERROR: Malformed journal entry in run {self.RUN}: {cut}")
        self.assertNotIn("Dropped the unterminated last line", result.output)
        self.assertTrue(journal_file.is_file())

    def reads_what_it_changed(
        self, io: RecoveryIO, paths: object, run_id: object, entry: object, backup_hash: object
    ) -> bool:
        """A step in _undo_install's place that reads a folder after making one inside it, which the preview cannot."""
        io.make_directories(self.skills_dir / "made")
        return io.hash_present(self.skills_dir) is not None

    def test_a_run_after_one_the_dry_run_cannot_tell_about_is_one_too_unless_its_journal_is_refused(self) -> None:
        # The later run is judged on the tree the first run's recovery leaves, which the preview could not tell, so it
        # is not judged at all; a journal recovery cannot read is refused whatever the tree.
        self.uncommitted_replacement()
        later, unread = "29991231-000000-aaaa", "29991231-000001-bad1"
        self.write_journal(later, install_entry("alpha", "sha256:" + "1" * 64))
        self.write(self.staging_run(unread) / "journal.jsonl", '{"op":"install","item":"alpha"\n')
        follows = f"recovery of run {self.RUN} comes first, and the dry run cannot tell what it leaves"
        with mock.patch.object(journal, "_undo_install", self.reads_what_it_changed):
            judged = self.assert_previewed_writing_nothing()
            self.assertEqual(
                [journal.PendingRun(later, recoverable=False, cannot_tell=follows), journal.PendingRun(unread, False)],
                judged[1:],
            )
            preview = self.deploy_fails("--all", "--dry-run", pattern="cannot tell")
        self.assert_refusal(
            preview.output,
            f"ERROR: The dry run cannot tell whether the next deployment will recover run {later}: {follows}.",
            stuck_line(unread),
            STOPS_HERE,
            see_recovery("When recovery fails"),
        )

    def test_a_run_whose_preview_meets_a_read_it_cannot_answer_is_one_the_dry_run_cannot_tell_about(self) -> None:
        # No step of recovery's reads a folder it changed something inside, so the step here is replaced by one that
        # does: the preview cannot answer it as recovery would, and the dry run must not say the next deployment stops.
        self.uncommitted_replacement()

        unreadable = platform_support.normalize(self.skills_dir)
        reason = f"{unreadable}: the preview cannot read a folder it changed something inside"
        with mock.patch.object(journal, "_undo_install", self.reads_what_it_changed):
            [judged] = self.assert_previewed_writing_nothing()
            self.assertEqual(journal.PendingRun(self.RUN, recoverable=False, cannot_tell=reason), judged)
            preview = self.deploy_fails("--all", "--dry-run", pattern="cannot tell")
        self.assert_refusal(
            preview.output,
            f"ERROR: The dry run cannot tell whether the next deployment will recover run {self.RUN}: {reason}.",
            STOPS_HERE,
            see_recovery("Interrupted deployments"),
        )
        self.assertNotIn(STUCK, preview.output)
        self.assertNotIn("Recovery of run", preview.output)

    def test_the_dry_run_judges_the_lock_again_after_its_preview(self) -> None:
        # A deployment that took the lock while the preview read would have its own journal judged as interrupted, so
        # the holder's refusal, not the preview's answer, is what the dry run gives.
        self.uncommitted_replacement()
        order: list[str] = []
        real_check, real_pending = lock.check_holder, journal.pending_runs

        def check(paths: object, probe: object) -> None:
            order.append("lock")
            if order.count("lock") == 2:
                raise DeployError("ERROR: synthetic holder took the lock", "Synthetic step.")
            real_check(paths, probe)  # type: ignore[arg-type]  # passed through as the dry run passed them

        def pending(paths: object, **keywords: bool) -> list[journal.PendingRun]:
            order.append("preview")
            return real_pending(paths, **keywords)  # type: ignore[arg-type]  # passed through as the dry run passed it

        with (
            mock.patch.object(lock, "check_holder", side_effect=check),
            mock.patch.object(journal, "pending_runs", side_effect=pending),
        ):
            result = self.deploy_fails("--all", "--dry-run", pattern="synthetic holder took the lock")
        self.assertEqual(["lock", "preview", "lock"], order)
        self.assertNotIn("Pending recovery", result.output)


class PreviewIOTests(unittest.TestCase):
    """The overlay answers each read as the disk would after the writes made through it, and never writes."""

    @override
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="preview-io."))).resolve()
        self.alpha = self.root / "alpha"
        (self.alpha).mkdir()
        (self.alpha / "SKILL.md").write_text("alpha\n", encoding="utf-8")
        self.preview = PreviewIO()
        self.laid_out()
        self.addCleanup(lambda: self.assertEqual(self.before, tree_state(self.root), "the preview wrote to the disk"))

    def laid_out(self) -> None:
        """Take the disk as the test's own fixtures leave it, which the preview must leave as it is."""
        self.before = tree_state(self.root)

    def test_a_moved_copy_is_read_where_it_stood_and_nothing_is_left_behind(self) -> None:
        moved = self.root / "alpha.deploying-bak"
        self.preview.relocate(self.alpha, moved)
        self.assertFalse(self.preview.is_occupied(self.alpha))
        self.assertEqual("nothing", self.preview.kind_of(self.alpha))
        self.assertIsNone(self.preview.hash_present(self.alpha))
        self.assertTrue(self.preview.is_occupied(moved))
        self.assertTrue(self.preview.is_directory(moved))
        self.assertFalse(self.preview.is_link_or_junction(moved))
        self.assertEqual("a folder", self.preview.kind_of(moved))
        self.assertEqual(hashing.hash_path(self.alpha), self.preview.hash_present(moved))
        self.assertEqual("a file", self.preview.kind_of(moved / "SKILL.md"))
        self.assertEqual((), self.preview.left_out(moved))
        # Moved back, it is read where it stands on disk again.
        self.preview.relocate(moved, self.alpha)
        self.assertEqual(hashing.hash_path(self.alpha), self.preview.hash_present(self.alpha))
        self.assertFalse(self.preview.is_occupied(moved))

    def test_a_file_read_as_a_folder_is_named_by_its_kind_unless_the_caller_takes_it_for_none(self) -> None:
        # As on disk: the destination check names a file where a root stands as no directory, never as missing, and
        # only a caller choosing folders among entries reads it as none, whether it stands where it was or was moved.
        moved = self.root / "alpha.deploying-bak"
        for path in (self.alpha / "SKILL.md", moved / "SKILL.md"):
            if path.parent == moved:
                self.preview.relocate(self.alpha, moved)
            with self.subTest(path=path.parent.name):
                with self.assertRaises(file_presence.NotADirectory):
                    self.preview.is_directory(path)
                self.assertFalse(self.preview.is_directory(path, other_is_absent=True))

    def test_a_move_refuses_a_taken_destination_and_a_missing_source_as_a_rename_does(self) -> None:
        beta = self.root / "beta"
        beta.mkdir()
        self.laid_out()
        with self.assertRaises(FileExistsError) as taken:
            self.preview.relocate(self.alpha, beta)
        with self.assertRaises(FileExistsError) as refused:
            DISK.relocate(self.alpha, beta)
        # The preview owes the disk's errno. It names the destination, as the check before a rename names it, and its
        # reason is the errno's own text, which a dry run prints in the step's ERROR line. Windows' own rename words
        # its refusal its own way and names the source first, so neither is compared with the disk's here.
        self.assertEqual(
            (refused.exception.errno, str(beta), os.strerror(errno.EEXIST)),
            (taken.exception.errno, taken.exception.filename, taken.exception.strerror),
        )
        # A move from nothing, or into a folder that is not there, fails on disk too and changes nothing, so the disk's
        # own move answers for each: the same error, naming the source and then the destination.
        for source, destination in (
            (self.root / "gone", self.root / "elsewhere"),
            (self.alpha, self.root / "unmade" / "alpha"),
        ):
            with self.subTest(destination=destination.name):
                with self.assertRaises(FileNotFoundError) as previewed:
                    self.preview.relocate(source, destination)
                with self.assertRaises(FileNotFoundError) as moved:
                    DISK.relocate(source, destination)
                self.assertEqual(
                    (errno.ENOENT, str(source), str(destination)),
                    (moved.exception.errno, moved.exception.filename, moved.exception.filename2),
                )
                self.assertEqual(
                    (moved.exception.errno, moved.exception.filename, moved.exception.filename2),
                    (previewed.exception.errno, previewed.exception.filename, previewed.exception.filename2),
                )
                # The reason is the errno's own text; the disk's may be the platform's wording of it instead.
                self.assertEqual(os.strerror(errno.ENOENT), previewed.exception.strerror)
        self.preview.remove_empty_folder(beta)
        with self.assertRaises(FileNotFoundError):
            self.preview.relocate(self.alpha, beta / "alpha")
        self.preview.relocate(self.alpha, beta)
        with self.assertRaises(FileNotFoundError):
            self.preview.relocate(self.alpha, self.root / "again")

    @FOLDERS_DENIABLE
    def test_a_write_the_disk_refuses_this_account_is_refused_as_the_disk_refuses_it(self) -> None:
        beta = self.root / "beta"
        inside, moved, run = self.alpha / "SKILL.md", beta / "alpha", beta / "made" / "run"
        sub = self.alpha / "sub"
        beta.mkdir()
        sub.mkdir()
        self.laid_out()
        writes: tuple[tuple[str, Path, Callable[[RecoveryIO], None]], ...] = (
            ("moved out of", self.root, lambda disk: disk.relocate(self.alpha, moved)),
            ("moved into", beta, lambda disk: disk.relocate(self.alpha, moved)),
            ("moved to another folder", self.alpha, lambda disk: disk.relocate(self.alpha, moved)),
            ("a file deleted", self.alpha, lambda disk: disk.remove_file(inside)),
            ("a folder deleted", self.alpha, lambda disk: disk.remove_empty_folder(sub)),
            ("folders made", beta, lambda disk: disk.make_directories(run)),
        )
        for name, place, write in writes:
            with self.subTest(name):
                with read_only(place):
                    with self.assertRaises(PermissionError) as previewed:
                        write(PreviewIO())
                    with self.assertRaises(PermissionError) as refused:
                        write(DISK)
                self.assertEqual(
                    (refused.exception.errno, refused.exception.strerror),
                    (previewed.exception.errno, previewed.exception.strerror),
                )
                self.assertEqual(
                    (refused.exception.filename, refused.exception.filename2),
                    (previewed.exception.filename, previewed.exception.filename2),
                )
        with read_only(self.alpha):
            # A folder keeps its place in the folder that holds it, so the same folder renamed is not written in.
            PreviewIO().relocate(self.alpha, self.root / "alpha.deploying-bak")
            # What the preview moved is written in where it stands on disk, and what it made is this account's own.
            preview = PreviewIO()
            preview.make_directories(run)
            preview.relocate(self.alpha, self.root / "aside")
            with self.assertRaises(PermissionError):
                preview.remove_file(self.root / "aside" / "SKILL.md")
        with read_only(beta):
            made = PreviewIO()
            made.make_directories(self.root / "run")
            made.relocate(self.alpha, self.root / "run" / "alpha")

    @DENIABLE
    def test_a_read_only_file_and_a_link_to_a_read_only_folder_move_to_another_folder(self) -> None:
        # Only a folder is written in as it changes the folder that holds it: neither a file nor a link is.
        beta = self.root / "beta"
        beta.mkdir()
        link, item = self.root / "link", self.root / "item.md"
        make_directory_link(link, self.alpha)
        item.write_text("item\n", encoding="utf-8")
        self.laid_out()
        with read_only(self.alpha), read_only(item):
            for source in (link, item):
                moved = beta / source.name
                with self.subTest(source=source.name):
                    preview = PreviewIO()
                    preview.relocate(source, moved)
                    self.assertTrue(preview.is_occupied(moved))
                    DISK.relocate(source, moved)
                    self.assertFalse(file_presence.is_occupied(source))
                    DISK.relocate(moved, source)

    @DENIABLE
    def test_a_journal_this_account_cannot_write_takes_no_line(self) -> None:
        journal_file = self.root / "journal.jsonl"
        journal_file.write_text("", encoding="utf-8")
        self.laid_out()
        with read_only(journal_file):
            for disk in (PreviewIO(), DISK):
                with self.assertRaises(PermissionError) as refused:
                    disk.record_line(journal_file, "{}")
                self.assertEqual(str(journal_file), os.fspath(refused.exception.filename))

    def test_a_copy_moved_into_a_folder_and_a_made_folder_move_with_what_holds_them(self) -> None:
        beta = self.root / "beta"
        beta.mkdir()
        (beta / "SKILL.md").write_text("beta\n", encoding="utf-8")
        self.laid_out()
        self.preview.relocate(beta, self.alpha / "beta")
        moved = self.root / "moved"
        self.preview.relocate(self.alpha, moved)
        self.assertEqual(hashing.hash_path(beta), self.preview.hash_present(moved / "beta"))
        self.assertEqual([moved / "beta"], self.preview.matching(moved, "beta"))
        made, moved_made = self.root / "made", self.root / "moved-made"
        self.preview.make_directories(made)
        self.preview.relocate(made, moved_made)
        self.assertTrue(self.preview.is_directory(moved_made))
        self.assertEqual(hashing.tree_hash({}), self.preview.hash_present(moved_made))
        self.assertFalse(self.preview.is_occupied(made))

    def test_a_removed_path_and_everything_below_it_read_as_nothing(self) -> None:
        self.preview.make_directories(self.alpha / "made")
        self.preview.remove_empty_folder(self.alpha / "made")
        self.preview.remove_file(self.alpha / "SKILL.md")
        self.preview.remove_empty_folder(self.alpha)
        for path in (self.alpha, self.alpha / "SKILL.md", self.alpha / "made"):
            self.assertFalse(self.preview.is_occupied(path))
            self.assertFalse(self.preview.is_directory(path, other_is_absent=True))
            self.assertEqual("nothing", self.preview.kind_of(path))
        self.assertEqual([], self.preview.matching(self.root, "alpha*"))
        self.assertEqual((), self.preview.left_out(self.alpha))

    def test_made_folders_hold_nothing_and_resolve_by_name_below_the_folder_that_holds_them(self) -> None:
        run = self.root / ".backups" / "20260101-000000-made"
        self.preview.make_directories(run)
        self.assertTrue(self.preview.is_occupied(run))
        with self.assertRaises(FileExistsError) as taken:
            self.preview.relocate(self.alpha, run)
        self.assertEqual(str(run), taken.exception.filename)
        for folder in (run.parent, run):
            self.assertTrue(self.preview.is_directory(folder))
            self.assertEqual("a folder", self.preview.kind_of(folder))
            self.assertFalse(self.preview.is_link_or_junction(folder))
        self.assertFalse(self.preview.is_occupied(run / "alpha"))
        self.assertEqual(hashing.tree_hash({}), self.preview.hash_present(run))
        self.assertEqual(
            f"{platform_support.canonical_directory(self.root)}/.backups/20260101-000000-made",
            self.preview.canonical_directory(run),
        )
        self.preview.relocate(self.alpha, run / "alpha")
        self.assertEqual(hashing.hash_path(self.alpha), self.preview.hash_present(run / "alpha"))
        # Making it again finds it there, and a file in the way is refused as mkdir refuses it.
        self.preview.make_directories(run)
        with self.assertRaises(FileExistsError) as in_the_way:
            self.preview.make_directories(run / "alpha" / "SKILL.md")
        self.assertEqual(
            (errno.EEXIST, os.strerror(errno.EEXIST), str(run / "alpha" / "SKILL.md")),
            (in_the_way.exception.errno, in_the_way.exception.strerror, in_the_way.exception.filename),
        )

    def test_a_listing_holds_what_the_preview_moved_in_and_not_what_it_moved_away(self) -> None:
        left = self.root / ".alpha.deploying-del.0001"
        left.mkdir()
        self.laid_out()
        spare = self.root / ".alpha.deploying-del.0002"
        self.preview.relocate(self.alpha, spare)
        self.assertEqual([left, spare], self.preview.matching(self.root, ".alpha.deploying-del.*"))
        self.preview.remove_empty_folder(left)
        self.assertEqual([spare], self.preview.matching(self.root, ".alpha.deploying-del.*"))
        # The preview refuses it itself, so a folder it made, which the disk never lists, refuses it too.
        made = self.root / "made"
        self.preview.make_directories(made)
        for folder in (self.root, made):
            for pattern in ("*/SKILL.md", "**"):
                with self.subTest(folder=folder.name, pattern=pattern), self.assertRaises(ValueError):
                    self.preview.matching(folder, pattern)

    def test_a_listing_with_what_the_preview_moved_in_has_the_disk_s_order_on_every_platform(self) -> None:
        for name in ("alpha.copy", "Zeta.copy"):
            (self.root / name).mkdir()
        self.laid_out()
        moved = self.root / "Yankee.copy"
        self.preview.relocate(self.alpha, moved)
        expected = [moved, self.root / "Zeta.copy", self.root / "alpha.copy"]
        with comparing_paths_as_windows():
            found = self.preview.matching(self.root, "*.copy")
            listed = [path for path in self.preview.listing(self.root) if path in expected]
        self.assertEqual((expected, expected), (found, listed))
        self.alpha.rename(moved)
        self.laid_out()
        with comparing_paths_as_windows():
            self.assertEqual(expected, DISK.matching(self.root, "*.copy"))

    def test_a_name_the_preview_moved_in_matches_as_the_folder_on_disk_compares_names(self) -> None:
        # One entry is on disk and one moved in by the preview, so both halves of the listing answer alike.
        on_disk, moved_in = self.root / "held.OLD", self.root / "moved.OLD"
        on_disk.mkdir()
        self.laid_out()
        self.preview.relocate(self.alpha, moved_in)
        both = [on_disk, moved_in]
        self.assertEqual(both if (self.root / "HELD.old").exists() else [], self.preview.matching(self.root, "*.old"))
        for folds in (True, False):
            with self.subTest(folds=folds), mock.patch.object(path_keys, "folds_case", return_value=folds):
                self.assertEqual(both if folds else [], self.preview.matching(self.root, "*.old"))

    def test_a_name_moved_into_a_folder_the_preview_moved_matches_as_that_folder_on_disk_compares_names(self) -> None:
        # The moved folder is on disk where it stood, so it is asked there, for its own entries and the one moved in.
        beta = self.root / "beta"
        beta.mkdir()
        (self.alpha / "held.OLD").mkdir()
        self.laid_out()
        self.preview.relocate(beta, self.alpha / "moved.OLD")
        moved = self.root / "moved"
        self.preview.relocate(self.alpha, moved)
        both = [moved / "held.OLD", moved / "moved.OLD"]
        for folds in (True, False):
            with (
                self.subTest(folds=folds),
                mock.patch.object(
                    path_keys, "folds_case", side_effect=lambda folder, folds=folds: folds == (folder == self.alpha)
                ),
            ):
                self.assertEqual(both if folds else [], self.preview.matching(moved, "*.old"))

    def test_a_name_moved_into_a_folder_the_preview_made_matches_as_that_folder_compares_names(self) -> None:
        # No such folder is on disk to list, so the folder itself is asked, and answers for the one name moved in.
        made = self.root / "made"
        moved_in = made / "moved.OLD"
        self.laid_out()
        self.preview.make_directories(made)
        self.preview.relocate(self.alpha, moved_in)
        for folds in (True, False):
            with (
                self.subTest(folds=folds),
                mock.patch.object(path_keys, "folds_case", return_value=folds),
                mock.patch.object(platform_support, "name_matches", wraps=path_keys.name_matches) as asked,
            ):
                self.assertEqual([moved_in] if folds else [], self.preview.matching(made, "*.old"))
                self.assertEqual([mock.call("moved.OLD", "*.old", made)], asked.call_args_list)

    def test_a_folder_the_preview_made_and_one_absent_are_listed_and_refused_as_the_disk_does(self) -> None:
        # A deletion finished in a folder the preview made lists what the preview moved into it, and stops where the
        # same deletion on disk stops, with the same warning; a folder that is not there, or that the preview removed,
        # is refused as the disk refuses it.
        deletion = self.root / ".alpha.deploying-del"
        journal_file = self.root / "journal.jsonl"
        record = {
            "op": "delete",
            "item": "alpha",
            "at": deletion.name,
            # SKILL.md's bytes as setUp wrote them, which on Windows end in CRLF.
            "files": {"SKILL.md": hashing.file_hash((self.alpha / "SKILL.md").read_bytes())},
        }
        journal_file.write_text(json.dumps(record) + "\n", encoding="utf-8")
        (self.root / "late.md").write_text("added late\n", encoding="utf-8")
        self.laid_out()
        deleting = journal._Deleting(journal_file, "20260101-000000-made", journal.DEFAULT_ROOT, "alpha", deletion)

        def answers(recovery_io: RecoveryIO, lines: Callable[[], list[str]]) -> tuple[object, ...]:
            recovery_io.make_directories(deletion)
            listed_empty = recovery_io.listing(deletion)
            recovery_io.relocate(self.alpha / "SKILL.md", deletion / "SKILL.md")
            recovery_io.relocate(self.root / "late.md", deletion / "late.md")
            # By name, a string, so the order is one platform-wide: a Windows path sorts ignoring case.
            listed = sorted(recovery_io.listing(deletion), key=lambda path: path.name)
            journal._finish_deletion(recovery_io, deleting)
            recovery_io.remove_empty_folder(self.alpha)
            refused = []
            for absent in (self.alpha, self.root / "absent"):
                with self.assertRaises(FileNotFoundError) as raised:
                    recovery_io.listing(absent)
                refused.append((raised.exception.errno, raised.exception.filename))
            return listed_empty, listed, lines(), refused

        previewed = answers(self.preview, lambda: self.preview.lines)
        self.assertEqual(self.before, tree_state(self.root), "the preview wrote to the disk")
        warned: list[str] = []
        with mock.patch.object(DISK, "warn", side_effect=lambda line: warned.append(f"  WARNING: {line}")):
            on_disk = answers(DISK, lambda: warned)
        self.laid_out()
        self.assertEqual(([], [deletion / "SKILL.md", deletion / "late.md"]), on_disk[:2])
        self.assertEqual(1, len(warned), warned)
        self.assertIn(f"{platform_support.normalize(deletion / 'late.md')} changed or was added", warned[0])
        self.assertEqual([(errno.ENOENT, str(self.alpha)), (errno.ENOENT, str(self.root / "absent"))], on_disk[3])
        self.assertEqual(on_disk, previewed)

    def test_a_path_is_keyed_as_its_folder_compares_names(self) -> None:
        self.preview.relocate(self.alpha, self.root / "aside")
        self.preview.make_directories(self.root / "ALPHA")
        folds = platform_support.name_key("ALPHA", self.root) == platform_support.name_key("alpha", self.root)
        self.assertEqual(folds, self.preview.is_occupied(self.alpha))

    def test_a_link_moved_into_another_folder_is_never_followed_from_where_it_stood(self) -> None:
        link = self.root / "link"
        make_directory_link(link, self.alpha)
        (self.root / "other").mkdir()
        self.laid_out()
        self.preview.relocate(link, self.root / "beside")
        self.assertTrue(self.preview.is_directory(self.root / "beside"))
        moved = self.root / "other" / "link"
        self.preview.relocate(self.root / "beside", moved)
        self.assertTrue(self.preview.is_occupied(moved))
        self.assertTrue(self.preview.is_link_or_junction(moved))
        follows = "the preview cannot follow a link it moved to another folder"
        resolves = "the preview cannot resolve a path through a copy it moved"
        for read, reason in (
            (self.preview.is_directory, follows),
            (self.preview.kind_of, follows),
            (lambda path: self.preview.matching(path, "*"), follows),
            (self.preview.canonical_directory, resolves),
        ):
            with self.subTest(reason=reason), self.assertRaises(OSError) as refused:
                read(moved)
            self.assertEqual(
                (errno.ENOTSUP, reason, str(moved)),
                (refused.exception.errno, refused.exception.strerror, refused.exception.filename),
            )
        # The first read the preview cannot answer is the one kept, named by its path.
        self.assertEqual(f"{platform_support.normalize(moved)}: {follows}", self.preview.cannot_tell)
        with self.assertRaises(OSError):
            self.preview.is_occupied(moved / "SKILL.md")
        # Hashing refuses a link without following it, wherever it stands, and so does the list of what it leaves out.
        for refusing in (self.preview.hash_present, self.preview.left_out):
            with self.subTest(read=refusing.__name__), self.assertRaises(DeployError):
                refusing(moved)

    def test_a_folder_the_preview_changed_something_inside_is_neither_hashed_nor_resolved_through(self) -> None:
        self.preview.make_directories(self.alpha / "made")
        for read in (self.preview.hash_present, self.preview.left_out):
            with self.subTest(read=read.__name__), self.assertRaises(OSError) as refused:
                read(self.alpha)
            self.assertEqual(errno.ENOTSUP, refused.exception.errno)
        moved = self.root / "moved"
        self.preview.relocate(self.alpha, moved)
        self.assertTrue(self.preview.is_directory(moved / "made"))
        self.assertFalse(self.preview.is_occupied(self.alpha / "made"))
        self.assertEqual(
            f"{platform_support.canonical_directory(self.root)}/moved", self.preview.canonical_directory(moved)
        )
        # A folder the preview made inside the moved copy resolves by name below it; what the disk holds there would be
        # resolved from where the copy stood, so it is refused.
        self.assertEqual(
            f"{platform_support.canonical_directory(self.root)}/moved/made",
            self.preview.canonical_directory(moved / "made"),
        )
        self.assertEqual(
            f"{platform_support.canonical_directory(self.root)}/moved/made/below/deeper",
            self.preview.canonical_directory(moved / "made" / "below" / "deeper"),
        )
        with self.assertRaises(OSError):
            self.preview.canonical_directory(moved / "SKILL.md")

    def test_lines_are_recorded_and_nothing_is_printed(self) -> None:
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            self.preview.warn("Cannot restore alpha")
            self.preview.report(["  ERROR: Install verification failed.", "  Next line."])
            self.preview.say("Recovering uncommitted run 20260101-000000-held (rolling back)...")
        self.assertEqual("", printed.getvalue())
        self.assertEqual(
            ["  WARNING: Cannot restore alpha", "  ERROR: Install verification failed.", "  Next line."],
            self.preview.lines,
        )
