"""The dry run and every run's configuration read hold no deployment lock, so another process may replace what they read
while they read it: a replace's moment is waited out, never read as a missing or unreadable file, and a deployment that
ran while the dry run read the home refuses the dry run, rather than letting it preview a home that is gone.

Each window is injected through the functions the suites already replace, never by timing.
"""

from __future__ import annotations

import errno
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import atomic_file
import file_lock
from harness import NO_WAITS, DeployerTestCase, meeting_a_replace

from deployer import plan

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


class DryRunRaceTests(DeployerTestCase):
    """A deployment that ran while the dry run read the home refuses the dry run, which prints no success line and
    no plan before the refusal."""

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
