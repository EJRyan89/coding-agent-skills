"""The dry run judges each pending run by recovery's own steps, run against an overlay that never writes."""

from __future__ import annotations

import contextlib
import errno
import importlib
import inspect
import io
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NoReturn, override
from unittest import mock

from harness import backup_entry, install_entry, make_directory_link, tree_state
from test_recovery_migration import RecoveryTestCase

from deployer import fsops, hashing, journal, lock, platform_support
from deployer.errors import DeployError, see_recovery
from deployer.recovery_io import PreviewIO

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation"))
from fsops_platform import FILESYSTEM_WRITES

STUCK = "cannot be recovered automatically"
UNVERIFIED = "  ERROR: Install verification failed. Retaining all backups and journal."
STOPS_HERE = "The dry run stops here: recovery changes what is installed, so a preview before it would be wrong."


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
        """The dry run's refusal of a run: the lines its recovery will print, then the run's ERROR line, followed at
        once by its steps, as recovery prints a run's lines before its own ERROR line."""
        error = f"ERROR: Run {run_id} {STUCK}; the next deployment will stop until it is reconciled by hand."
        self.assert_refusal(output, error, STOPS_HERE, see_recovery("When recovery fails"))
        printed = output.splitlines()
        at = printed.index(error)
        self.assertEqual(list(lines), printed[at - len(lines) : at])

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

        def pending(paths: object) -> list[journal.PendingRun]:
            order.append("preview")
            return real_pending(paths)  # type: ignore[arg-type]  # passed through as the dry run passed it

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

    def test_a_move_refuses_a_taken_destination_and_a_missing_source_as_a_rename_does(self) -> None:
        beta = self.root / "beta"
        beta.mkdir()
        self.laid_out()
        with self.assertRaises(FileExistsError) as taken:
            self.preview.relocate(self.alpha, beta)
        self.assertEqual((errno.EEXIST, str(beta)), (taken.exception.errno, taken.exception.filename))
        with self.assertRaises(FileNotFoundError) as missing:
            self.preview.relocate(self.root / "gone", self.root / "elsewhere")
        self.assertEqual(str(self.root / "gone"), missing.exception.filename)
        with self.assertRaises(FileNotFoundError) as unmade:
            self.preview.relocate(self.alpha, self.root / "unmade" / "alpha")
        self.assertEqual(str(self.root / "unmade" / "alpha"), unmade.exception.filename)
        self.preview.remove(self.root / "unmade")
        self.preview.remove(beta)
        with self.assertRaises(FileNotFoundError):
            self.preview.relocate(self.alpha, beta / "alpha")
        self.preview.relocate(self.alpha, beta)
        with self.assertRaises(FileNotFoundError):
            self.preview.relocate(self.alpha, self.root / "again")

    def test_a_removed_path_and_everything_below_it_read_as_nothing(self) -> None:
        self.preview.make_directories(self.alpha / "made")
        self.preview.remove(self.alpha)
        for path in (self.alpha, self.alpha / "SKILL.md", self.alpha / "made"):
            self.assertFalse(self.preview.is_occupied(path))
            self.assertFalse(self.preview.is_directory(path, other_is_absent=True))
            self.assertEqual("nothing", self.preview.kind_of(path))
        self.assertEqual([], self.preview.matching(self.root, "alpha*"))
        self.assertEqual((), self.preview.left_out(self.alpha))

    def test_made_folders_hold_nothing_and_resolve_by_name_below_the_folder_that_holds_them(self) -> None:
        run = self.root / ".backups" / "20260101-000000-made"
        self.preview.make_directories(run)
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
        with self.assertRaises(FileExistsError):
            self.preview.make_directories(run / "alpha" / "SKILL.md")

    def test_a_listing_holds_what_the_preview_moved_in_and_not_what_it_moved_away(self) -> None:
        left = self.root / ".alpha.deploying-del.0001"
        left.mkdir()
        self.laid_out()
        spare = self.root / ".alpha.deploying-del.0002"
        self.preview.relocate(self.alpha, spare)
        self.assertEqual([left, spare], self.preview.matching(self.root, ".alpha.deploying-del.*"))
        self.preview.remove(left)
        self.assertEqual([spare], self.preview.matching(self.root, ".alpha.deploying-del.*"))
        with self.assertRaises(ValueError):
            self.preview.matching(self.root, "*/SKILL.md")

    def test_a_path_is_keyed_as_its_folder_compares_names(self) -> None:
        self.preview.remove(self.root / "ALPHA")
        folds = platform_support.name_key("ALPHA", self.root) == platform_support.name_key("alpha", self.root)
        self.assertEqual(not folds, self.preview.is_occupied(self.alpha))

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
        for read in (self.preview.is_directory, self.preview.kind_of, self.preview.canonical_directory):
            with self.subTest(read=read.__name__), self.assertRaises(OSError) as refused:
                read(moved)
            self.assertEqual(errno.ENOTSUP, refused.exception.errno)
        with self.assertRaises(OSError):
            self.preview.is_occupied(moved / "SKILL.md")
        # Hashing refuses a link without following it, wherever it stands.
        with self.assertRaises(DeployError):
            self.preview.hash_present(moved)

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
