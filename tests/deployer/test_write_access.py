"""The dry run refuses each place the deployment could not write, with the deployment's own line, and no other place.

Each row takes this account's write access to one place away, then compares what the dry run and the deployment print.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import override

from harness import SOURCE_ID, DeployerTestCase, Result, forward, probe_returning
from test_generated_sequences import killed_at
from test_permission_denial import can_deny_access

from deployer import platform_support

# Each leaves out a test on a platform, or for a user, where the mode it sets refuses nothing.
DENIABLE = unittest.skipUnless(can_deny_access(), "a mode refuses root nothing on Linux and macOS")
FOLDERS_DENIABLE = unittest.skipIf(platform_support.WINDOWS, "a folder's mode refuses nothing on Windows")

SKIP_ALLOWED = {
    "<module>": "DENIABLE and FOLDERS_DENIABLE leave out, for root on Linux and macOS and on Windows, a test whose "
    "mode refuses nothing there, so that its outcome never depends on who runs it",
}

PREVIEW = "--dry-run"
# The steps after the refusals, as docs/recovery.md's readers meet them.
CHECK_THE_PATH = (
    "Check that the path exists and that you can read it, then retry.",
    "Rerun with --debug to see the traceback.",
)
MAKE_IT_WRITABLE = (
    "Give your account write access to it, or replace it with a directory you own, then retry.",
    'See "Backups" in docs/recovery.md.',
)
DELETE_THE_RECORD = (
    "Delete it once no deployment is running, then retry.",
    'See "The deployment lock" in docs/recovery.md.',
)
GONE = probe_returning(alive=False, start_time=None)


@DENIABLE
@contextlib.contextmanager
def read_only(place: Path) -> Iterator[None]:
    folder = place.is_dir()
    place.chmod(0o500 if folder else 0o400)
    try:
        yield
    finally:
        # A deployment that took the lock file deletes it.
        if place.exists():
            place.chmod(0o755 if folder else 0o600)


@DENIABLE
class WriteAccessTests(DeployerTestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.make_agent("reviewer", "Review the change.")
        self.make_skill("alpha", "Alpha at {{HOME}}", ["HOME"], agent_deps=["reviewer"])
        self.make_config()

    def deployed_then_changed(self) -> None:
        """Deploy both items, then change the source of each, so the next run changes the skills and agents roots and
        leaves the adapters root alone."""
        self.deploy_ok("--all")
        self.make_agent("reviewer", "Review the changed change.")
        self.make_skill("alpha", "Alpha, changed, at {{HOME}}", ["HOME"], agent_deps=["reviewer"])

    def name(self, folder: Path) -> str:
        return folder.relative_to(self.home).as_posix()

    def error(self, result: Result) -> str:
        errors = [line for line in result.output.splitlines() if line.startswith("ERROR: ")]
        self.assertEqual(1, len(errors), result.output)
        return errors[0]

    def refused_alike(self, error: str, *steps: str, inside: bool = False, changes_home: str = "") -> None:
        """The dry run is refused with `error`, a permission denied, and the deployment with the same line, or, for
        `inside`, with the same action on something in the folder the dry run names, each with these steps after it."""
        line = f"{error}: Permission denied"
        previewed = self.deploy_fails("--all", PREVIEW, pattern="ERROR", probe=GONE)
        deployed = self.deploy_fails("--all", pattern="ERROR", probe=GONE, changes_home=changes_home)
        preview, run = self.error(previewed), self.error(deployed)
        self.assertEqual(line, preview.removesuffix("."))
        self.assert_refusal(previewed.output, preview, *steps)
        self.assert_refusal(deployed.output, run, *steps)
        if inside:
            self.assertTrue(run.startswith(f"{error}/") and run.endswith(": Permission denied"), run)
        else:
            self.assertEqual(preview, run)

    def stale_record(self) -> None:
        self.write(self.lock_dir / "info.json", json.dumps({"pid": 4242, "token": "x", "start_time": 1}))

    def test_a_lock_file_this_account_cannot_write_is_refused(self) -> None:
        self.deployed_then_changed()
        lock_file = self.paths.lock_file
        lock_file.touch()
        with read_only(lock_file):
            self.refused_alike(f"ERROR: Could not open the deployment lock: {forward(lock_file)}", *CHECK_THE_PATH)

    @FOLDERS_DENIABLE
    def test_a_deployer_folder_the_lock_cannot_be_taken_in_is_refused_before_a_pending_recovery(self) -> None:
        self.deployed_then_changed()
        lock_file, record = self.paths.lock_file, forward(self.lock_dir)
        with contextlib.suppress(SystemExit), killed_at(2):
            self.deploy("--all", changes_home="the run is killed as it writes its journal")
        self.assertIn("Pending recovery", self.deploy_ok("--all", PREVIEW).output)
        with read_only(self.paths.deployer_dir):
            self.refused_alike(f"ERROR: Could not open the deployment lock: {forward(lock_file)}", *CHECK_THE_PATH)
        lock_file.touch()
        with read_only(self.paths.deployer_dir):
            self.refused_alike(f"ERROR: Could not make the deployment lock's record: {record}", *CHECK_THE_PATH)
        self.stale_record()
        with read_only(self.paths.deployer_dir):
            self.refused_alike(f"ERROR: Could not remove the stale lock {record}", *DELETE_THE_RECORD)

    @FOLDERS_DENIABLE
    def test_a_folder_the_run_writes_in_is_refused(self) -> None:
        self.deployed_then_changed()
        roots = (self.skills_dir, self.agents_dir, self.claude_agents_dir)
        for root in roots:
            with self.subTest(root=self.name(root), backups="absent"), read_only(root):
                self.refused_alike(
                    f"ERROR: Backup path is not writable: {forward(root / '.backups')}", *MAKE_IT_WRITABLE
                )
            (root / ".backups").mkdir()
            with self.subTest(root=self.name(root), backups="read-only"), read_only(root / ".backups"):
                self.refused_alike(
                    f"ERROR: Backup path is not writable: {forward(root / '.backups')}", *MAKE_IT_WRITABLE
                )
        for folder in (self.paths.staging_root, self.skills_dir, self.claude_agents_dir):
            with self.subTest(folder=self.name(folder)), read_only(folder):
                self.refused_alike(
                    f"ERROR: Could not finish the deployment: {forward(folder)}", *CHECK_THE_PATH, inside=True
                )

    @FOLDERS_DENIABLE
    def test_a_backups_folder_this_account_cannot_search_is_refused_by_both_runs_naming_it(self) -> None:
        self.deployed_then_changed()
        backups = self.claude_agents_dir / ".backups"
        backups.mkdir()
        unreadable = {backups: "the test denies this account every access to it"}
        backups.chmod(0)
        self.addCleanup(backups.chmod, 0o755)
        for arguments in ((PREVIEW,), ()):
            result = self.deploy_fails("--all", *arguments, pattern="ERROR", unreadable=unreadable)
            error = self.error(result)
            self.assertIn(forward(backups), error)
            self.assertTrue(error.endswith(": Permission denied"), error)

    @FOLDERS_DENIABLE
    def test_the_places_are_asked_about_in_the_order_the_deployment_writes_them(self) -> None:
        self.deployed_then_changed()
        for root in (self.skills_dir, self.claude_agents_dir):
            (root / ".backups").mkdir()
        # The first place of each pair is the one the deployment stops at while both are read-only.
        backups, staging = self.claude_agents_dir / ".backups", self.paths.staging_root
        with read_only(backups), read_only(staging):
            self.refused_alike(f"ERROR: Backup path is not writable: {forward(backups)}", *MAKE_IT_WRITABLE)
        with read_only(staging), read_only(self.skills_dir):
            self.refused_alike(
                f"ERROR: Could not finish the deployment: {forward(staging)}", *CHECK_THE_PATH, inside=True
            )
        # Only the agent changes, so its root is written before the manifest in the skills root is.
        self.make_skill("alpha", "Alpha at {{HOME}}", ["HOME"], agent_deps=["reviewer"])
        agents = self.claude_agents_dir
        with read_only(self.skills_dir), read_only(agents):
            self.refused_alike(
                f"ERROR: Could not finish the deployment: {forward(agents)}", *CHECK_THE_PATH, inside=True
            )
        # A missing root is made after the staging folder is written in and before any item moves.
        missing = self.home / ".agents"
        shutil.rmtree(missing)
        with read_only(self.home), read_only(staging):
            self.refused_alike(
                f"ERROR: Could not finish the deployment: {forward(staging)}", *CHECK_THE_PATH, inside=True
            )
        with read_only(self.home), read_only(agents):
            self.refused_alike(f"ERROR: Could not finish the deployment: {forward(missing)}", *CHECK_THE_PATH)

    @FOLDERS_DENIABLE
    def test_the_skills_root_is_refused_when_only_the_manifest_changes(self) -> None:
        self.deploy_ok("--all")
        (self.skills_dir / ".backups").mkdir()
        with read_only(self.skills_dir):
            self.refused_alike(
                f"ERROR: Could not finish the deployment: {forward(self.skills_dir)}", *CHECK_THE_PATH, inside=True
            )

    @FOLDERS_DENIABLE
    def test_a_root_the_first_deployment_cannot_make_is_refused(self) -> None:
        made = "a first deployment makes the folders before the one refused, which its rollback leaves"
        for above, missing in ((self.home / ".claude", self.skills_dir), (self.home, self.home / ".agents")):
            with self.subTest(missing=missing.name), read_only(above):
                self.assertFalse(missing.exists())
                self.refused_alike(
                    f"ERROR: Could not finish the deployment: {forward(missing)}", *CHECK_THE_PATH, changes_home=made
                )

    @FOLDERS_DENIABLE
    def test_a_read_only_folder_the_run_does_not_write_in_is_not_refused(self) -> None:
        self.deployed_then_changed()
        # The adapter does not change, and an installed skill's folder is moved, never written in.
        (self.agents_dir / ".backups").mkdir()
        for folder in (self.agents_dir, self.skills_dir / "alpha"):
            with self.subTest(folder=self.name(folder)), read_only(folder):
                self.deploy_ok("--all", PREVIEW)
                self.deploy_ok("--all")
            self.make_skill("alpha", "Alpha, changed again, at {{HOME}}", ["HOME"], agent_deps=["reviewer"])

    @FOLDERS_DENIABLE
    def test_a_pending_recovery_is_reported_beside_a_read_only_root(self) -> None:
        self.deployed_then_changed()
        (self.agents_dir / ".backups").mkdir()
        with contextlib.suppress(SystemExit), killed_at(2):
            self.deploy("--all", changes_home="the run is killed as it writes its journal")
        with read_only(self.agents_dir):
            self.assertIn("Pending recovery", self.deploy_ok("--all", PREVIEW).output)
            self.assertIn("Recovery complete.", self.deploy_ok("--all").output)
        self.assertIn(SOURCE_ID, self.manifest()["sources"])
