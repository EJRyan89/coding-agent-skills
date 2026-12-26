"""The dry run and every run's configuration read hold no deployment lock, so another process may replace what they read
while they read it: a replace's moment is waited out, never read as a missing or unreadable file, and a deployment that
ran while the dry run read the home refuses the dry run, rather than letting it preview a home that is gone.

Each window is injected through the functions the suites already replace, never by timing.
"""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import re
import sys
import threading
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import atomic_file
import file_lock
from harness import NO_WAITS, DeployerTestCase, meeting_a_replace
from test_permission_denial import makes_file_links

from deployer import fsops, journal, manifest, pipeline, plan, platform_support, report
from deployer.paths import Paths

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

RACE_REFUSAL = (
    "ERROR: A deployment ran while this dry run read the home, so this dry run cannot say what the next deployment "
    "does.\nRerun the dry run once no deployment is running.\n"
    'See "The deployment lock" in docs/recovery.md.\n'
)
RENDERED = "Rendered and validated in memory (dry run)."


class DryRunReadsTests(DeployerTestCase):
    """A replace of the manifest or the configuration, met by a read without the lock, is waited out."""

    def deployed(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        self.deploy_ok("--all")

    def test_a_manifest_a_replace_hides_from_each_presence_check_is_read_whole_by_the_dry_run(self) -> None:
        # Every check of whether the manifest is there finds nothing until the waits of the first are spent: on
        # Windows, a replace may hide the name that long. Read as missing, the manifest would preview a fresh install
        # of what is installed.
        self.deployed()
        with meeting_a_replace(self.paths.manifest_file, hidden=len(atomic_file.REFUSAL_WAITS)) as events:
            result = self.deploy_ok("--all", "--dry-run")
        self.assertEqual({"UNCHANGED": ["alpha"]}, self.report_groups(result.output, "DRY RUN"))
        self.assertIn("absent", events)

    def test_a_configuration_a_replace_hides_or_holds_for_delete_is_read_once_the_replace_is_done(self) -> None:
        # configure replaces the configuration without the lock, so any run may meet the replace's moment: the name
        # hidden, or the old file held for delete and every open refused.
        self.deployed()
        config = self.config_file()
        real_read_bytes = Path.read_bytes
        refusals = {"left": 0}

        def read_bytes(path: Path) -> bytes:
            if path == config and refusals["left"]:
                refusals["left"] -= 1
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
            return real_read_bytes(path)

        for hidden, refused in ((1, 0), (0, 1)):
            with self.subTest(hidden=hidden, refused=refused):
                refusals["left"] = refused
                with (
                    meeting_a_replace(config, hidden=hidden) as events,
                    mock.patch.object(Path, "read_bytes", read_bytes),
                ):
                    result = self.deploy_ok("--all", "--dry-run")
                self.assertEqual({"UNCHANGED": ["alpha"]}, self.report_groups(result.output, "DRY RUN"))
                self.assertEqual(0, refusals["left"])
                self.assertEqual(["absent"] * hidden, events[:hidden])


class ManifestDigestTests(DeployerTestCase):
    """The re-check's digest of the manifest as it stands is a load's digest of the same text, None where no manifest
    is, and, for bytes that are not UTF-8, an answer no load's digest can be, so such a swap reads as a change."""

    def test_a_manifest_that_is_not_utf_8_digests_as_its_sentinel_which_no_load_gives(self) -> None:
        path = self.paths.manifest_file
        path.parent.mkdir(parents=True, exist_ok=True)
        self.assertIsNone(manifest.current_digest(path))
        self.assertIsNone(manifest.load(path).digest)
        path.write_bytes(b'{"manifest_version": \xff}\n')
        self.assertEqual("not UTF-8", manifest.current_digest(path))
        text = json.dumps({"manifest_version": manifest.MANIFEST_VERSION, "sources": {}}) + "\n"
        path.write_text(text, encoding="utf-8")
        loaded = manifest.load(path).digest
        self.assertRegex(str(loaded), r"^[0-9a-f]{64}$")
        self.assertEqual(loaded, manifest.current_digest(path))


class RaceCase(DeployerTestCase):
    """A deployed home, and a change made between the dry run's last read of it and its re-check."""

    def deployed(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        self.deploy_ok("--all")

    def during_the_plan(self, meanwhile: Callable[[], None]) -> Any:
        """plan.build, the dry run's last read of the home, followed by `meanwhile`, as a deployment between that read
        and the dry run's re-check would act."""
        real = plan.build

        def build(*arguments: Any, **keywords: Any) -> Any:
            entries = real(*arguments, **keywords)
            meanwhile()
            return entries

        return mock.patch.object(plan, "build", build)


class DryRunRaceTests(RaceCase):
    """A deployment that ran while the dry run read the home refuses the dry run, which prints no success line and
    no plan before the refusal."""

    def assert_refused(self, result_output: str) -> None:
        self.assertIn(RACE_REFUSAL, result_output)
        self.assertNotIn(RENDERED, result_output)
        self.assertNotIn("=== DRY RUN ===", result_output)

    def test_a_dry_run_no_deployment_meets_prints_its_plan_after_the_success_line(self) -> None:
        self.deployed()
        result = self.deploy_ok("--all", "--dry-run")
        self.assertLess(result.output.index(RENDERED), result.output.index("=== DRY RUN ==="))
        self.assertNotIn("A deployment ran", result.output)

    def test_a_deployment_holding_the_lock_at_the_re_check_refuses_the_dry_run(self) -> None:
        self.deployed()
        handles: list[int] = []

        def take() -> None:
            handle = file_lock.take(self.paths.lock_file)
            assert handle is not None
            handles.append(handle)
            self.addCleanup(file_lock.release, handle, self.paths.lock_file)

        with self.during_the_plan(take):
            result = self.deploy_fails(
                "--all",
                "--dry-run",
                pattern="A deployment ran while this dry run read the home",
                changes_home="the test takes the deployment lock, as a deployment starting during the dry run does",
            )
        self.assertTrue(handles)
        self.assert_refused(result.output)

    def test_a_manifest_rewritten_while_the_dry_run_read_refuses_it(self) -> None:
        self.deployed()

        def rewrite() -> None:
            data = json.loads(self.paths.manifest_file.read_text(encoding="utf-8"))
            data["last_run_id"] = "20990101T000000Z-00000000"
            self.paths.manifest_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

        with self.during_the_plan(rewrite):
            result = self.deploy_fails(
                "--all",
                "--dry-run",
                pattern="A deployment ran while this dry run read the home",
                changes_home="the test rewrites the manifest, as a deployment that commits during the dry run does",
            )
        self.assert_refused(result.output)

    def test_a_manifest_removed_while_the_dry_run_read_refuses_it(self) -> None:
        self.deployed()
        with self.during_the_plan(self.paths.manifest_file.unlink):
            result = self.deploy_fails(
                "--all",
                "--dry-run",
                pattern="A deployment ran while this dry run read the home",
                changes_home="the test removes the manifest the dry run read",
            )
        self.assert_refused(result.output)

    def test_a_run_folder_added_or_removed_while_the_dry_run_read_refuses_it(self) -> None:
        self.deployed()
        left = self.paths.staging_root / "20990101T000000Z-00000001"
        left.mkdir(parents=True)
        added = self.paths.staging_root / "20990101T000000Z-00000002"
        for meanwhile, why in (
            (added.mkdir, "the test adds a run folder, as a deployment starting during the dry run does"),
            (left.rmdir, "the test removes a run folder, as a deployment finishing during the dry run does"),
        ):
            with self.subTest(why=why):
                with self.during_the_plan(meanwhile):
                    result = self.deploy_fails(
                        "--all",
                        "--dry-run",
                        pattern="A deployment ran while this dry run read the home",
                        changes_home=why,
                    )
                self.assert_refused(result.output)

    def test_a_run_folder_there_throughout_refuses_nothing(self) -> None:
        # A run folder with no journal entries, which recovery only deletes, is not pending, and is the same at the
        # re-check: it is no deployment that ran meanwhile.
        self.deployed()
        (self.paths.staging_root / "20990101T000000Z-00000001").mkdir(parents=True)
        result = self.deploy_ok("--all", "--dry-run")
        self.assertEqual({"UNCHANGED": ["alpha"]}, self.report_groups(result.output, "DRY RUN"))

    def test_a_re_check_read_refused_past_its_waits_ends_the_dry_run_with_the_read_s_refusal(self) -> None:
        self.deployed()
        real_read_text = Path.read_text
        reads = {"count": 0}

        def read_text(path: Path, *positional: Any, **keywords: Any) -> str:
            if path == self.paths.manifest_file:
                reads["count"] += 1
                if reads["armed"]:
                    raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
            return real_read_text(path, *positional, **keywords)

        reads["armed"] = 0

        def arm() -> None:
            reads["armed"] = 1

        with (
            mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS),
            mock.patch.object(Path, "read_text", read_text),
            self.during_the_plan(arm),
        ):
            result = self.deploy_fails("--all", "--dry-run", pattern="Could not read the manifest")
        self.assertNotIn(RENDERED, result.output)
        self.assertNotIn("=== DRY RUN ===", result.output)

    def test_a_manifest_that_is_not_utf_8_at_the_re_check_refuses_the_dry_run(self) -> None:
        # The re-check reads no text from a manifest swapped for bytes that are not UTF-8, so it digests none: that is
        # never the digest the dry run read, and the dry run refuses rather than reading the swap as no change.
        self.deployed()

        def swap() -> None:
            self.paths.manifest_file.write_bytes(b'{"manifest_version": \xff}\n')

        with self.during_the_plan(swap):
            result = self.deploy_fails(
                "--all",
                "--dry-run",
                pattern="A deployment ran while this dry run read the home",
                changes_home="the test swaps the manifest for bytes that are not UTF-8 during the dry run",
            )
        self.assert_refused(result.output)


class DryRunOwnershipRaceTests(RaceCase):
    """A deployment that commits after the dry run decided which checkout owns the source refuses the dry run: the
    ownership read is the manifest the re-check compares too."""

    def assert_refused(self, result_output: str) -> None:
        self.assertIn(RACE_REFUSAL, result_output)
        self.assertNotIn(RENDERED, result_output)
        self.assertNotIn("=== DRY RUN ===", result_output)

    def after_the_ownership_read(self, meanwhile: Callable[[], None]) -> Any:
        """journal.dry_run_baseline, the dry run's first call after its ownership read, preceded by `meanwhile`."""
        real = journal.dry_run_baseline

        def baseline(*arguments: Any, **keywords: Any) -> Any:
            meanwhile()
            return real(*arguments, **keywords)

        return mock.patch.object(journal, "dry_run_baseline", baseline)

    def test_a_takeover_committed_after_the_ownership_read_refuses_the_dry_run(self) -> None:
        self.deployed()
        clone = self.snapshot_source("Second Clone (2)")
        skill = clone / "skills" / "alpha" / "SKILL.md"
        skill.write_bytes(skill.read_bytes().replace(b"Alpha", b"Alpha from the second clone"))
        taken: list[int] = []

        def take_over() -> None:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = pipeline.run(["--all", "--take-over-source"], Paths(clone, self.home), stdin=io.StringIO(""))
            taken.append(code)

        with self.after_the_ownership_read(take_over):
            result = self.deploy_fails(
                "--all",
                "--dry-run",
                pattern="A deployment ran while this dry run read the home",
                changes_home="the second clone takes the source over and commits during the dry run",
            )
        self.assertEqual([0], taken)
        recorded = json.loads(self.paths.manifest_file.read_text(encoding="utf-8"))["sources"]["test/skills"]
        self.assertTrue(platform_support.same_directory(Path(recorded["source_dir"]), clone))
        self.assert_refused(result.output)

    def test_a_manifest_rewritten_after_the_ownership_read_refuses_the_dry_run(self) -> None:
        self.deployed()

        def rewrite() -> None:
            data = json.loads(self.paths.manifest_file.read_text(encoding="utf-8"))
            data["last_run_id"] = "20990101T000000Z-00000000"
            self.paths.manifest_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

        with self.after_the_ownership_read(rewrite):
            result = self.deploy_fails(
                "--all",
                "--dry-run",
                pattern="A deployment ran while this dry run read the home",
                changes_home="the test rewrites the manifest, as a deployment that commits during the dry run does",
            )
        self.assert_refused(result.output)


class DryRunBaselineRaceTests(RaceCase):
    """A deployment that runs whole between two of the dry run's first reads, committed or interrupted, is reported as
    a pending recovery or refuses the dry run, and never meets a plan that says neither."""

    # Each window opens as the named read returns, in the dry run's order. The first is before the baseline, the others
    # after it.
    OWNERSHIP, BESIDE, PENDING = "_reject_other_checkout", "check_manifest_beside_runs", "pending_runs"

    def after(self, name: str, meanwhile: Callable[[], None]) -> Any:
        """The dry run's read `name`, followed once by `meanwhile`, whose own calls to it are left alone."""
        module = pipeline if name == self.OWNERSHIP else journal
        real = getattr(module, name)
        started: list[bool] = []

        def read(*arguments: Any, **keywords: Any) -> Any:
            answer = real(*arguments, **keywords)
            if not started:
                started.append(True)
                meanwhile()
            return answer

        return mock.patch.object(module, name, read)

    def committed(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(0, pipeline.run(["--all"], self.paths, stdin=io.StringIO("")))

    def interrupted(self) -> None:
        """A deployment killed with its first journal entry written and nothing changed yet, so the plan reads the home
        as it was, and the run folder alone shows the run."""
        real = fsops.append_line

        def append_line(path: Path, line: str) -> None:
            real(path, line)
            raise SystemExit(1)

        with mock.patch.object(fsops, "append_line", append_line), self.assertRaises(SystemExit):
            self.committed()

    def test_a_deployment_between_two_of_the_dry_run_s_reads_never_meets_a_plan(self) -> None:
        refused = (1, "A deployment ran while this dry run read the home")
        pending = (0, "Pending recovery: the next deployment will recover run ")
        cases = (
            (self.OWNERSHIP, self.committed, refused),
            (self.OWNERSHIP, self.interrupted, pending),
            (self.BESIDE, self.committed, refused),
            (self.BESIDE, self.interrupted, pending),
            (self.PENDING, self.committed, refused),
            (self.PENDING, self.interrupted, refused),
        )
        self.deployed()
        for number, (window, meanwhile, (code, line)) in enumerate(cases):
            with self.subTest(window=window, meanwhile=meanwhile.__name__):
                # A skill to update, so the deployment meanwhile has a change to journal.
                self.make_skill("alpha", f"Alpha, edit {number}")
                with self.after(window, meanwhile):
                    result = self.deploy(
                        "--all", "--dry-run", changes_home="the test runs a deployment during the dry run"
                    )
                self.assertEqual(code, result.code, result.output)
                self.assertIn(line, result.output)
                self.assertNotIn(RENDERED, result.output)
                self.assertNotIn("=== DRY RUN ===", result.output)
                # Recover what the interrupted deployment left, so each case starts from a settled home.
                self.deploy_ok("--all", probe=lambda pid: platform_support.ProcessStatus(False, None))


class DryRunRefusedPlanRaceTests(RaceCase):
    """A plan refused over what a deployment is changing right then is the race refusal, never advice about the home
    as the plan caught it: a dry run once told the user to remove a backup that was the only copy of their skill."""

    EDIT = "The user's own edit"
    WHY = "the test runs a deployment during the dry run"
    TRANSIENT = "alpha.deploying-bak"

    def edited(self) -> None:
        """A deployed alpha the user edited, with a new version to deploy over it."""
        self.deployed()
        self.make_skill("alpha", "Alpha, next version")
        self.write(self.skills_dir / "alpha" / "SKILL.md", f"---\nname: alpha\n---\n\n{self.EDIT}\n")

    def before_the_plan(self, meanwhile: Callable[[], None]) -> Any:
        """The dry run's last look for a pending recovery, followed by `meanwhile`: every read of the plan, its check
        for a taken backup name included, comes after it. A deployment never takes this look."""
        real = report.stop_for_pending_recovery

        def looked(*arguments: Any, **keywords: Any) -> Any:
            answer = real(*arguments, **keywords)
            meanwhile()
            return answer

        return mock.patch.object(report, "stop_for_pending_recovery", looked)

    def at_the_install(self, act: Callable[[], None]) -> Any:
        """fsops.append_line, running `act` before the entry that installs alpha is written: its previous copy then
        stands at its transient backup name alone."""
        real = fsops.append_line

        def append_line(path: Path, line: str) -> None:
            entry = json.loads(line)
            if (entry["op"], entry["item"]) == ("install", "alpha"):
                act()
            real(path, line)

        return mock.patch.object(fsops, "append_line", append_line)

    def forced(self) -> int:
        return pipeline.run(["--all", "--force-item", "alpha"], self.paths, stdin=io.StringIO(""))

    def assert_race_refusal(self, output: str) -> None:
        self.assertIn(RACE_REFUSAL, output)
        self.assertNotIn("transient backup already exists", output)
        self.assertNotIn("Resolve or remove", output)
        self.assertNotIn("=== DRY RUN ===", output)
        # The state that made the plan refuse was there, holding the only copy of the edit.
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assertIn(self.EDIT, (self.skills_dir / self.TRANSIENT / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_deployment_killed_while_it_replaces_an_item_refuses_the_dry_run_as_a_race(self) -> None:
        self.edited()

        def kill() -> None:
            raise SystemExit(1)

        def killed() -> None:
            with self.at_the_install(kill), self.assertRaises(SystemExit):
                self.forced()

        with self.before_the_plan(killed):
            result = self.deploy("--all", "--dry-run", changes_home=self.WHY)
        self.assertEqual(1, result.code, result.output)
        self.assert_race_refusal(result.output)

    def test_a_deployment_still_replacing_an_item_refuses_the_dry_run_as_a_race_and_keeps_the_backup(self) -> None:
        self.edited()
        paused, resume = threading.Event(), threading.Event()
        codes: list[int] = []

        def pause() -> None:
            paused.set()
            self.assertTrue(resume.wait(60))

        running = threading.Thread(target=lambda: codes.append(self.forced()), daemon=True)

        def started() -> None:
            running.start()
            self.assertTrue(paused.wait(60))

        with self.at_the_install(pause):
            try:
                with self.before_the_plan(started):
                    result = self.deploy("--all", "--dry-run", changes_home=self.WHY)
                self.assertTrue(running.is_alive())
                self.assertEqual(1, result.code, result.output)
                self.assert_race_refusal(result.output)
            finally:
                resume.set()
                running.join(60)
        self.assertEqual([0], codes)
        [kept] = (self.skills_dir / ".backups").glob("*/alpha/SKILL.md")
        self.assertIn(self.EDIT, kept.read_text(encoding="utf-8"))

    def test_a_read_that_fails_while_a_deployment_runs_refuses_the_dry_run_as_a_race(self) -> None:
        self.deployed()

        def taken() -> None:
            handle = file_lock.take(self.paths.lock_file)
            assert handle is not None
            self.addCleanup(file_lock.release, handle, self.paths.lock_file)

        gone = FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(self.skills_dir / "alpha"))
        with self.before_the_plan(taken), mock.patch.object(plan, "build", side_effect=gone):
            result = self.deploy("--all", "--dry-run", changes_home=self.WHY)
        self.assertEqual(1, result.code, result.output)
        self.assertIn(RACE_REFUSAL, result.output)

    def test_a_look_for_interrupted_runs_that_fails_as_a_deployment_runs_refuses_the_dry_run_as_a_race(self) -> None:
        # Each look reads the run folder a deployment deletes as it finishes, so it can fail on a home that is well.
        for name in ("check_manifest_beside_runs", "pending_runs"):
            with self.subTest(look=name):
                self.edited()
                real, started = getattr(journal, name), list[int]()

                def look(
                    *arguments: Any, real: Any = real, started: list[int] = started, name: str = name, **keywords: Any
                ) -> Any:
                    if started:  # the deployment's own look
                        return real(*arguments, **keywords)
                    started.append(1)
                    self.assertEqual(0, self.forced())
                    raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), name)

                with mock.patch.object(journal, name, look):
                    result = self.deploy("--all", "--dry-run", changes_home=self.WHY)
                self.assertEqual(1, result.code, result.output)
                self.assertIn(RACE_REFUSAL, result.output)
                self.assertNotIn("Could not finish the dry run", result.output)

    def test_a_run_judged_stuck_as_its_deployment_finishes_refuses_the_dry_run_as_a_race(self) -> None:
        # Its journal read before the commit and its items after it, a run that finished cleanly judges as one whose
        # recovery would stop until the user reconciled it by hand.
        self.edited()
        paused, resume = threading.Event(), threading.Event()
        codes: list[int] = []
        running = threading.Thread(target=lambda: codes.append(self.forced()), daemon=True)
        commit, read = pipeline._commit_manifest, journal._read_journals

        def committing(*arguments: Any, **keywords: Any) -> None:
            paused.set()
            self.assertTrue(resume.wait(60))
            commit(*arguments, **keywords)

        def reading(*arguments: Any, **keywords: Any) -> Any:
            if running.ident is not None:  # the deployment's own read, or one after it
                return read(*arguments, **keywords)
            running.start()
            self.assertTrue(paused.wait(60))
            found = read(*arguments, **keywords)
            resume.set()
            running.join(60)
            return found

        with (
            mock.patch.object(pipeline, "_commit_manifest", committing),
            mock.patch.object(journal, "_read_journals", reading),
        ):
            result = self.deploy("--all", "--dry-run", changes_home=self.WHY)
        self.assertEqual([0], codes)
        self.assertEqual(1, result.code, result.output)
        self.assertIn(RACE_REFUSAL, result.output)
        self.assertNotIn("would stop", result.output)
        self.assertNotIn("reconciled by hand", result.output)

    def test_a_second_look_that_fails_is_reported_in_place_of_the_plan_s_advice(self) -> None:
        # What it could not read may be a deployment's, so the advice about the backup is not given over it.
        self.deployed()
        self.make_skill("alpha", "Alpha, next version")
        self.write(self.skills_dir / self.TRANSIENT / "SKILL.md", "an older copy\n")
        refused = PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(self.paths.staging_root))
        with mock.patch.object(journal, "refuse_a_deployment_meanwhile", side_effect=refused):
            result = self.deploy_fails("--all", "--dry-run", pattern=re.escape(str(refused.strerror)))
        self.assertNotIn("Resolve or remove", result.output)

    def test_a_backup_no_deployment_explains_keeps_its_own_refusal(self) -> None:
        self.deployed()
        self.make_skill("alpha", "Alpha, next version")
        self.write(self.skills_dir / self.TRANSIENT / "SKILL.md", "an older copy\n")
        result = self.deploy_fails("--all", "--dry-run", pattern="transient backup already exists at")
        self.assertNotIn(RACE_REFUSAL, result.output)


class DryRunReCheckLockTests(RaceCase):
    """What stands in the lock file's place at the re-check, and a stat, open, or lock the re-check's one try of the
    lock cannot make, refuse the dry run with the lines a deployment's own check of the lock gives."""

    def refused(self, meanwhile: Callable[[], None], why: str, *lines: str) -> None:
        self.deployed()
        with self.during_the_plan(meanwhile):
            result = self.deploy_fails("--all", "--dry-run", pattern=lines[0], changes_home=why)
        self.assert_refusal(result.output, *lines)
        self.assertNotIn(RENDERED, result.output)
        self.assertNotIn("=== DRY RUN ===", result.output)

    def kind_refusal(self, found: str) -> tuple[str, ...]:
        shown = platform_support.normalize(self.paths.lock_file)
        return (
            f"ERROR: The deployment lock's file {shown} is {found}.",
            "Move it out of the way once you know what it is, then retry.",
            'See "The deployment lock" in docs/recovery.md.',
        )

    def replaced_by(self, make: Callable[[Path], None]) -> Callable[[], None]:
        def replace() -> None:
            self.paths.lock_file.unlink(missing_ok=True)
            make(self.paths.lock_file)

        return replace

    def test_a_folder_at_the_lock_file_refuses_the_dry_run(self) -> None:
        self.refused(
            self.replaced_by(Path.mkdir),
            "the test puts a folder in the lock file's place during the dry run",
            *self.kind_refusal("not a regular file"),
        )

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO")
    def test_a_fifo_at_the_lock_file_refuses_the_dry_run_unopened(self) -> None:
        def make_fifo(path: Path) -> None:
            os.mkfifo(path)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo

        self.refused(
            self.replaced_by(make_fifo),
            "the test puts a FIFO in the lock file's place during the dry run",
            *self.kind_refusal("not a regular file"),
        )

    @LINKABLE
    def test_a_link_at_the_lock_file_refuses_the_dry_run(self) -> None:
        target = self.home / "elsewhere"
        target.write_text("", encoding="utf-8")
        self.refused(
            self.replaced_by(lambda path: path.symlink_to(target)),
            "the test puts a link in the lock file's place during the dry run",
            *self.kind_refusal("a link, not the regular file the deployer makes"),
        )

    def test_a_lock_the_file_system_refuses_at_the_re_check_refuses_the_dry_run(self) -> None:
        shown = platform_support.normalize(self.paths.lock_file)
        refusal = file_lock.FileLockError(errno.ENOLCK, os.strerror(errno.ENOLCK), str(self.paths.lock_file))
        armed: list[bool] = []
        real = file_lock.held_elsewhere

        def held_elsewhere(path: Path) -> bool:
            if armed:
                raise refusal
            return real(path)

        with mock.patch.object(file_lock, "held_elsewhere", held_elsewhere):
            self.refused(
                lambda: armed.append(True),
                "the test refuses the re-check's lock, as a file system's lock service may",
                f"ERROR: Could not lock {shown}: {refusal.strerror}.",
            )

    def denied(self) -> PermissionError:
        return PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(self.paths.lock_file))

    def open_or_stat_refused(self) -> str:
        return f"ERROR: Could not open the deployment lock: {platform_support.normalize(self.paths.lock_file)}: " + (
            os.strerror(errno.EACCES)
        )

    def test_a_lock_file_the_re_check_cannot_open_refuses_the_dry_run(self) -> None:
        armed: list[bool] = []
        real = file_lock.held_elsewhere

        def held_elsewhere(path: Path) -> bool:
            if armed:
                raise self.denied()
            return real(path)

        with mock.patch.object(file_lock, "held_elsewhere", held_elsewhere):
            self.refused(
                lambda: armed.append(True),
                "the test refuses the re-check's open of the lock file",
                self.open_or_stat_refused(),
            )

    def test_a_lock_file_the_re_check_cannot_stat_refuses_the_dry_run(self) -> None:
        armed: list[bool] = []
        real = Path.stat

        def lock_stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if armed and path == self.paths.lock_file:
                raise self.denied()
            return real(path, follow_symlinks=follow_symlinks)

        with mock.patch.object(Path, "stat", lock_stat):
            self.refused(
                lambda: armed.append(True),
                "the test refuses the re-check's look at the lock file",
                self.open_or_stat_refused(),
            )
