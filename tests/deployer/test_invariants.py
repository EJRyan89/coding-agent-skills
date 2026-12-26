"""The deployer invariants every deployer suite holds through the harness, and the ones no other suite reaches.

The harness compares the source tree around every deployment a test runs, and the home around every refusal; the
tests here show each comparison failing on a deployment that breaks its invariant and passing on one that keeps it.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import sys
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, override
from unittest import mock

import file_lock
import harness
import pytest
from harness import (
    FAILS_PARTWAY,
    DeployerTestCase,
    Deployment,
    deployer,
    deployment,
    forward,
    make_directory_link,
    remove_directory_link,
    tree_state,
)
from test_permission_denial import can_deny_access

from deployer import cli, journal, pipeline, platform_support, render
from deployer.errors import DeployError
from deployer.names import transient_name
from deployer.paths import Paths

# Leaves out a test whose permission refuses root nothing on Linux and macOS, where no mode stops root.
DENIABLE = unittest.skipUnless(can_deny_access(), "a mode refuses root nothing on Linux and macOS")

SKIP_ALLOWED = {
    "<module>": "DENIABLE leaves out, for root on Linux and macOS, a test whose permission refuses root nothing "
    "there, so that its outcome never depends on who runs it, as test_permission_denial.can_deny_access reads the "
    "user",
}

REFUSAL = "ERROR: synthetic refusal"
# The Everyone group, by its well-known SID.
EVERYONE = "*S-1-1-0"


class TreeStateTests(DeployerTestCase):
    def tree(self, name: str) -> Path:
        tree = self.root / name
        self.write(tree / "a" / "file.txt", "one\n")
        self.write(tree / "b.txt", "two\n")
        return tree

    def test_a_changed_byte_an_added_directory_and_a_removed_file_each_change_the_state(self) -> None:
        unchanged = tree_state(self.tree("unchanged"))
        self.assertEqual({"a", "a/file.txt", "b.txt"}, set(unchanged))
        self.assertEqual(unchanged, tree_state(self.tree("identical")))
        changes: dict[str, Callable[[Path], object]] = {
            "a byte": lambda tree: self.write(tree / "a" / "file.txt", "One\n"),
            "a directory": lambda tree: (tree / "a" / "empty").mkdir(),
            "a removed file": lambda tree: (tree / "b.txt").unlink(),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                tree = self.tree(name)
                change(tree)
                self.assertNotEqual(unchanged, tree_state(tree))

    def test_a_write_through_a_link_out_of_the_tree_changes_the_state_and_one_inside_is_counted_once(self) -> None:
        tree, outside = self.tree("linked"), self.root / "outside"
        self.write(outside / "kept.txt", "kept\n")
        make_directory_link(tree / "out", outside)
        make_directory_link(tree / "in", tree / "a")
        before = tree_state(tree)
        self.assertIn("out/kept.txt", before)
        self.assertNotIn("in/file.txt", before)
        self.write(outside / "kept.txt", "changed\n")
        self.assertNotEqual(before, tree_state(tree))
        self.write(outside / "kept.txt", "kept\n")
        self.assertEqual(before, tree_state(tree))
        # A link back into the tree from outside it is not followed again.
        make_directory_link(outside / "back", tree)
        self.assertNotIn("out/back/b.txt", tree_state(tree))

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
    def test_a_link_out_of_the_tree_to_a_fifo_records_its_kind_and_never_opens_it(self) -> None:
        tree, outside = self.tree("piped"), self.root / "outside-pipe"
        fifo, kept = outside / "pipe", outside / "kept.txt"
        outside.mkdir()
        os.mkfifo(fifo)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        self.write(kept, "kept\n")
        (tree / "pipe").symlink_to(fifo)
        (tree / "kept").symlink_to(kept)
        read = harness._READ_BYTES

        # Opening a FIFO blocks until a writer comes, so the comparison would hang: a read of anything but a regular
        # file fails the test instead.
        def regular_only(path: Path) -> bytes:
            if not stat.S_ISREG(path.stat().st_mode):
                raise AssertionError(f"the harness read {path}, which is no regular file")
            return read(path)

        with mock.patch.object(harness, "_READ_BYTES", regular_only):
            state = tree_state(tree)
        self.assertEqual(f"link {fifo} special {stat.S_IFIFO:o}", state["pipe"])
        self.assertEqual(f"link {kept} file {hashlib.sha256(b'kept\n').hexdigest()}", state["kept"])

    def test_a_folder_that_cannot_be_listed_fails_the_state_and_a_root_nothing_is_at_holds_nothing(self) -> None:
        tree = self.tree("unlisted")
        unlisted = tree / "a"
        listing = os.scandir

        def refuse(path: Any) -> Any:
            if Path(path) == unlisted:
                raise PermissionError(13, "Access is denied", str(path))
            return listing(path)

        # Read as empty, the folder would hide a change made inside it from the comparison.
        with mock.patch.object(os, "scandir", side_effect=refuse), self.assertRaises(PermissionError):
            tree_state(tree)
        self.assertEqual({}, tree_state(self.root / "nothing-here"))
        # A folder the test names as one it makes unlistable is recorded so, and no other is excused with it.
        with mock.patch.object(os, "scandir", side_effect=refuse):
            state = tree_state(tree, {unlisted: "the test denies its listing"})
            with self.assertRaises(PermissionError):
                tree_state(tree, {tree / "elsewhere": "the test denies another folder"})
        self.assertEqual({"a": "unreadable", "b.txt": state["b.txt"]}, state)


def failing_after_applying() -> mock._patch[mock.MagicMock | mock.AsyncMock]:
    """Make the deployment fail with REFUSAL once it has applied its plan: a refusal moved after the mutation."""
    apply = pipeline._apply

    def apply_then_refuse(*arguments: Any) -> None:
        apply(*arguments)
        raise DeployError(REFUSAL)

    return mock.patch("deployer.pipeline._apply", side_effect=apply_then_refuse)


def rendering_then(action: Callable[[], object]) -> mock._patch[mock.MagicMock | mock.AsyncMock]:
    """Run action as the deployment renders, as a renderer that wrote into its source would."""
    real_render = render.render

    def render_then_act(*arguments: Any) -> render.Staged:
        staged = real_render(*arguments)
        action()
        return staged

    return mock.patch("deployer.render.render", side_effect=render_then_act)


class RefusalBeforeMutationGuardTests(DeployerTestCase):
    """deploy_fails holds a refusal to the home it found, whatever the refusal's message."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.make_skill("alpha", "Alpha at {{HOME}}", ["HOME"])
        self.make_config()

    def test_a_refusal_raised_before_the_deployment_changes_anything_passes(self) -> None:
        with mock.patch("deployer.pipeline._apply", side_effect=DeployError(REFUSAL)):
            self.deploy_fails("--all", pattern=REFUSAL)
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_a_refusal_raised_after_the_deployment_changed_the_home_fails_the_test(self) -> None:
        with failing_after_applying(), self.assertRaises(AssertionError) as caught:
            self.deploy_fails("--all", pattern=REFUSAL)
        self.assertIn("the refusal changed the home", str(caught.exception))
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_a_failure_that_states_why_it_changes_the_home_passes(self) -> None:
        with failing_after_applying():
            self.deploy_fails("--all", pattern=REFUSAL, changes_home="the run fails after it installed alpha")
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_a_refusal_that_leaves_only_the_empty_lock_file_a_release_keeps_passes(self) -> None:
        # On Windows a release keeps its lock file, since deleting it races any handle another process holds on it.
        self.assertFalse(self.paths.lock_file.exists())
        with (
            mock.patch.object(file_lock, "DELETES_AT_RELEASE", False),
            mock.patch("deployer.pipeline._apply", side_effect=DeployError(REFUSAL)),
        ):
            self.deploy_fails("--all", pattern=REFUSAL)
        self.assertTrue(self.paths.lock_file.is_file())
        self.assertEqual(b"", self.paths.lock_file.read_bytes())

    def test_a_lock_file_a_refusal_leaves_is_a_change_unless_it_is_the_empty_one_a_release_keeps(self) -> None:
        # Each run starts with no lock file and leaves one: kept by a release that should have deleted it, written with
        # content, or an empty file beside the lock file's path.
        def leaving(path: Path, content: bytes) -> Callable[..., None]:
            def refuse(*_arguments: object, **_keywords: object) -> None:
                path.write_bytes(content)
                raise DeployError(REFUSAL)

            return refuse

        def letting_go_only(descriptor: int, _path: Path, _remove: object = None) -> None:
            os.close(descriptor)

        other = self.paths.deployer_dir / ".deploy.lock.kept"
        for name, deletes, refuse, release in (
            ("a release that deletes", True, DeployError(REFUSAL), letting_go_only),
            ("content in the lock file", False, leaving(self.paths.lock_file, b"held"), file_lock.release),
            ("an empty file beside it", False, leaving(other, b""), file_lock.release),
        ):
            with self.subTest(name):
                for each in (self.paths.lock_file, other):
                    each.unlink(missing_ok=True)
                with (
                    mock.patch.object(file_lock, "DELETES_AT_RELEASE", deletes),
                    mock.patch.object(file_lock, "release", release),
                    mock.patch("deployer.pipeline._apply", side_effect=refuse),
                    self.assertRaises(AssertionError) as caught,
                ):
                    self.deploy_fails("--all", pattern=REFUSAL)
                self.assertIn("the refusal changed the home", str(caught.exception))

    def test_a_refusal_into_another_home_is_held_to_that_home(self) -> None:
        other = self.root / "canary home"
        other.mkdir()
        with failing_after_applying(), self.assertRaises(AssertionError) as caught:
            self.deploy_fails("--all", "--canary-home", str(other), pattern=REFUSAL, home=other)
        self.assertIn("the refusal changed the home", str(caught.exception))


class SourceImmutabilityGuardTests(DeployerTestCase):
    """Every deployment a test runs through the harness leaves its source byte for byte as it found it."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json(shared_assets={"shared-doc.md": "owner"})
        self.make_skill("alpha", "Alpha at {{HOME}}", ["HOME"], ["shared-doc.md"])
        self.make_shared_asset("shared-doc.md", "Shared at {{HOME}}")
        self.make_config()

    def test_a_deployment_that_renders_without_touching_its_source_passes(self) -> None:
        before = tree_state(self.source)
        self.deploy_ok("--all")
        self.deploy_ok("--all", "--dry-run")
        self.assertEqual(before, tree_state(self.source))
        self.assertIn("{{HOME}}", (self.source / "skills" / "alpha" / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_deployment_that_rewrites_a_template_fails_the_test(self) -> None:
        template = self.source / "skills" / "shared-doc.md"
        for arguments in (("--all",), ("--all", "--dry-run")):
            with self.subTest(arguments=arguments):
                self.make_shared_asset("shared-doc.md", "Shared at {{HOME}}")
                rewrite = rendering_then(lambda: template.write_bytes(b"Shared at rendered\n"))
                with rewrite, self.assertRaises(AssertionError) as caught:
                    self.deploy(*arguments)
                self.assertIn("the deployment changed its source", str(caught.exception))

    def test_a_deployment_that_leaves_a_file_in_its_source_fails_the_test(self) -> None:
        cache = self.source / "skills" / "alpha" / "__pycache__"

        def leave_bytecode() -> None:
            cache.mkdir()
            (cache / "tool.cpython-311.pyc").write_bytes(b"\x00")

        with rendering_then(leave_bytecode), self.assertRaises(AssertionError) as caught:
            self.deploy("--all")
        self.assertIn("the deployment changed its source", str(caught.exception))


class CLIImmutabilityGuardTests(DeployerTestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()

    def test_a_cli_refusal_before_mutation_passes(self) -> None:
        result = self.run_cli("--include", "alpha")
        self.assertEqual(2, result.code, result.output)
        self.assertIn("--include can only be used with --all", result.output)

    def test_a_cli_refusal_after_mutating_the_home_fails_the_test(self) -> None:
        with failing_after_applying(), self.assertRaisesRegex(AssertionError, "the refusal changed the home"):
            self.run_cli("--all")
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_a_cli_failure_that_states_why_it_changes_the_home_passes(self) -> None:
        with failing_after_applying():
            result = self.run_cli("--all", changes_home="the run fails after it installed alpha")
        self.assertEqual(1, result.code, result.output)
        self.assertIn(REFUSAL, result.output)

    def test_a_cli_refusal_cannot_change_an_existing_byte_in_either_tree(self) -> None:
        for tree, message in (
            (self.source, "the deployment changed its source"),
            (self.home, "the refusal changed the home"),
        ):
            with self.subTest(tree=tree.name):
                path = tree / "existing.txt"
                path.write_bytes(b"before\n")

                def refuse(*_arguments: Any, target: Path = path) -> int:
                    target.write_bytes(b"Before\n")
                    return 2

                with (
                    mock.patch.object(cli, "main", side_effect=refuse),
                    self.assertRaisesRegex(AssertionError, message),
                ):
                    self.run_cli("--bogus")

    def test_changes_home_never_allows_a_cli_refusal_to_mutate_its_source(self) -> None:
        with (
            rendering_then(lambda: self.write(self.source / "unexpected.txt", "mutation\n")),
            failing_after_applying(),
            self.assertRaisesRegex(AssertionError, "the deployment changed its source"),
        ):
            self.run_cli("--all", changes_home="the run fails after it installed alpha")

    def test_a_cli_refusal_checks_the_alternate_source_and_canary_home(self) -> None:
        alternate = self.snapshot_source("alternate")
        canary = self.root / "canary"
        canary.mkdir()
        for tree, message in (
            (alternate, "the deployment changed its source"),
            (canary, "the refusal changed the home"),
        ):
            with self.subTest(tree=tree.name):

                def refuse(_arguments: list[str], paths: Paths, _stdin: object, target: Path = tree) -> int:
                    self.assertEqual(self.home, paths.home)
                    self.assertEqual(alternate, paths.source_dir)
                    self.write(target / "unexpected.txt", "mutation\n")
                    return 1

                with (
                    mock.patch.object(cli, "main", side_effect=refuse),
                    self.assertRaisesRegex(AssertionError, message),
                ):
                    self.run_cli("--all", "--canary-home", str(canary), source=alternate, refusal_home=canary)

    def test_cli_success_and_cancellation_keep_the_input_stream_semantics(self) -> None:
        for stdin, code in (("1\n", 0), ("", 130)):
            with self.subTest(code=code):
                result = self.run_cli("--dry-run", stdin=stdin)
                self.assertEqual(code, result.code, result.output)

    def test_configure_refusals_use_the_same_guard(self) -> None:
        def refuse(*_arguments: Any, **_options: Any) -> int:
            self.write(self.home / "unexpected.txt", "mutation\n")
            return 1

        with (
            mock.patch("deployer.configure.run", side_effect=refuse),
            self.assertRaisesRegex(AssertionError, "the refusal changed the home"),
        ):
            self.configure()


def killed_after_applying() -> mock._patch[mock.MagicMock | mock.AsyncMock]:
    """Kill the deployment once it has applied its plan, as SystemExit raised past the pipeline ends it."""
    return mock.patch("deployer.pipeline._finalize", side_effect=SystemExit(1))


class RaisingRunGuardTests(DeployerTestCase):
    """A run that raises, as a killed deployment does, is held to its source and home before the exception reaches the
    test."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.make_skill("alpha", "Alpha at {{HOME}}", ["HOME"])
        self.make_config()

    def test_a_killed_run_that_rewrites_its_source_fails_the_test(self) -> None:
        with (
            rendering_then(lambda: self.write(self.source / "unexpected.txt", "mutation\n")),
            killed_after_applying(),
            self.assertRaisesRegex(AssertionError, "the deployment changed its source") as caught,
        ):
            self.deploy("--all", changes_home=FAILS_PARTWAY)
        self.assertIsInstance(caught.exception.__context__, SystemExit)

    def test_a_killed_run_that_changes_the_home_without_saying_why_fails_the_test(self) -> None:
        with killed_after_applying(), self.assertRaisesRegex(AssertionError, "the refusal changed the home"):
            self.deploy("--all")
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_a_killed_run_that_says_why_it_changes_the_home_raises_its_own_exception(self) -> None:
        with killed_after_applying(), self.assertRaises(SystemExit):
            self.deploy("--all", changes_home=FAILS_PARTWAY)
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_a_raising_refusal_that_changes_the_home_fails_the_test(self) -> None:
        def refuse(*_arguments: Any) -> int:
            self.write(self.home / "unexpected.txt", "mutation\n")
            raise RuntimeError("synthetic escape")

        with (
            mock.patch.object(cli, "main", side_effect=refuse),
            self.assertRaisesRegex(AssertionError, "the refusal changed the home"),
        ):
            self.run_cli("--all")


class CheckoutProgramGuardTests(DeployerTestCase):
    """A program run against a copy of this checkout is held to the same comparisons as a deployment."""

    def environment(self) -> dict[str, str]:
        return {**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home)}

    def test_a_program_that_leaves_its_checkout_alone_passes_with_its_streams_apart(self) -> None:
        program = "import sys\nprint('out')\nprint('err', file=sys.stderr)\nsys.exit(3)\n"
        result = self.run_in_checkout(program, environment=self.environment())
        self.assertEqual((3, "out\n", "err\n"), (result.code, result.stdout, result.stderr))

    def test_a_program_that_writes_into_its_checkout_fails_the_test(self) -> None:
        program = "import pathlib, sys\n(pathlib.Path(sys.argv[1]) / 'unexpected.txt').write_text('mutation')\n"
        with self.assertRaisesRegex(AssertionError, "the deployment changed its source"):
            self.run_in_checkout(program, environment=self.environment())

    def test_a_failing_program_that_changes_the_home_without_saying_why_fails_the_test(self) -> None:
        program = "import pathlib, sys\n(pathlib.Path(sys.argv[2]) / 'unexpected.txt').write_text('x')\nsys.exit(1)\n"
        with self.assertRaisesRegex(AssertionError, "the refusal changed the home"):
            self.run_in_checkout(program, str(self.home), environment=self.environment())


class FreshHomeGuardTests(DeployerTestCase):
    """The fixture home starts empty, as a fresh profile folder does, so a refusal that makes a root is seen."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.make_skill("alpha", "Alpha")

    def test_the_fixture_home_starts_empty(self) -> None:
        self.assertEqual({}, tree_state(self.home))

    def test_a_refusal_that_makes_a_managed_root_fails_the_test(self) -> None:
        def refuse(*_arguments: Any) -> int:
            (self.home / ".claude" / "skills").mkdir(parents=True)
            return 1

        with (
            mock.patch.object(cli, "main", side_effect=refuse),
            self.assertRaisesRegex(AssertionError, "the refusal changed the home"),
        ):
            self.run_cli("--all")

    def test_a_cancelled_configure_leaves_a_fresh_home_empty(self) -> None:
        result = self.configure(stdin="")
        self.assertEqual(130, result.code, result.output)
        self.assertEqual({}, tree_state(self.home))


class EntryPointGuardTests(DeployerTestCase):
    """deploy.py run as a program runs from a copy of this checkout, which the harness compares around the run."""

    def home_environment(self) -> dict[str, str]:
        return {"HOME": str(self.home), "USERPROFILE": str(self.home)}

    def test_a_child_whose_environment_names_another_home_is_never_started(self) -> None:
        other = self.root / "other home"
        started: list[list[str]] = []

        def record(arguments: list[str], _environment: object = None) -> platform_support.ToolResult:
            started.append(arguments)
            return platform_support.ToolResult(0, "")

        for environment in ({}, {"HOME": str(other), "USERPROFILE": str(other)}):
            with self.subTest(environment=environment):
                with (
                    mock.patch("deployer.platform_support.run_tool", side_effect=record),
                    self.assertRaisesRegex(AssertionError, "not the fixture home"),
                ):
                    self.run_entry_point("--help", environment=environment)
                with self.assertRaisesRegex(AssertionError, "not the fixture home"):
                    self.run_in_checkout("raise SystemExit(0)", environment=environment)
        self.assertEqual([], started)
        with mock.patch("deployer.platform_support.run_tool", side_effect=record):
            self.assertEqual(0, self.run_entry_point("--help", environment=self.home_environment()).code)
        self.assertEqual(1, len(started))

    def test_no_deployer_test_inherits_a_contributors_runtime_folder(self) -> None:
        own = {"CLAUDE_CONFIG_DIR": str(self.root / "own claude"), "COPILOT_HOME": str(self.root / "own copilot")}
        with mock.patch.dict(os.environ, own):
            started = DeployerTestCase()
            started.setUp()
            try:
                self.assertEqual(set(), own.keys() & os.environ.keys())
            finally:
                started.doCleanups()
            self.assertEqual(own, {name: os.environ.get(name) for name in own})

    def test_a_second_entry_point_run_reuses_the_copy(self) -> None:
        seen: list[str] = []

        def record(arguments: list[str], _environment: object = None) -> platform_support.ToolResult:
            seen.append(arguments[2])
            return platform_support.ToolResult(0, "")

        with mock.patch("deployer.platform_support.run_tool", side_effect=record):
            self.run_entry_point("--help", environment=self.home_environment())
            self.run_entry_point("--help", environment=self.home_environment())
        self.assertEqual([str(self.root / "repository" / "deploy.py")] * 2, seen)

    def test_an_entry_point_run_that_changes_its_checkout_fails_the_test(self) -> None:
        def write_beside(arguments: list[str], _environment: object = None) -> platform_support.ToolResult:
            Path(arguments[2]).with_name("unexpected.txt").write_bytes(b"mutation\n")
            return platform_support.ToolResult(0, "")

        with (
            mock.patch("deployer.platform_support.run_tool", side_effect=write_beside),
            self.assertRaisesRegex(AssertionError, "the deployment changed its source"),
        ):
            self.run_entry_point("--help", environment=self.home_environment())

    def test_an_entry_point_run_names_the_copy_and_not_the_checkout(self) -> None:
        seen: list[str] = []

        def record(arguments: list[str], _environment: object = None) -> platform_support.ToolResult:
            seen.append(arguments[2])
            return platform_support.ToolResult(0, "printed\n")

        with mock.patch("deployer.platform_support.run_tool", side_effect=record):
            result = self.run_entry_point("--help", environment=self.home_environment())
        self.assertEqual((0, "printed\n"), (result.code, result.output))
        self.assertEqual([str(self.root / "repository" / "deploy.py")], seen)


class PermanentBackupTests(DeployerTestCase):
    """A permanent backup, .backups/<run-id>/<name>, survives every later deployment and the uninstall."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.make_agent("reviewer", "Review the change.")
        self.make_skill("alpha", "Alpha at {{HOME}}", ["HOME"], agent_deps=["reviewer"])
        self.make_config()

    def backups(self) -> dict[Path, dict[str, str]]:
        return {
            root: tree_state(root / ".backups")
            for root in (self.skills_dir, self.claude_agents_dir)
            if (root / ".backups").is_dir()
        }

    def force_over_an_edit(self, edit: str) -> str:
        self.append(self.skills_dir / "alpha" / "SKILL.md", f"{edit}\n")
        self.append(self.claude_agents_dir / "reviewer.md", f"{edit}\n")
        self.deploy_ok("--all", "--force-item", "alpha", "--force-item", "reviewer")
        return str(self.manifest()["last_run_id"])

    def test_permanent_backups_survive_later_deployments_and_the_uninstall(self) -> None:
        self.deploy_ok("--all")
        first = self.force_over_an_edit("# first edit")
        kept = self.backups()
        self.assertEqual({self.skills_dir, self.claude_agents_dir}, set(kept))
        self.assertIn(f"{first}/alpha/SKILL.md", kept[self.skills_dir])
        self.assertIn(f"{first}/reviewer.md", kept[self.claude_agents_dir])
        second = self.force_over_an_edit("# second edit")
        self.assertNotEqual(first, second)
        after_second = self.backups()
        for root, state in kept.items():
            self.assertLessEqual(state.items(), after_second[root].items(), root)
        self.make_skill("alpha", "Updated alpha at {{HOME}}", ["HOME"], agent_deps=["reviewer"])
        self.deploy_ok("--all")
        self.assertEqual(after_second, self.backups())
        self.deploy_ok(stdin="none\n")
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assertFalse((self.claude_agents_dir / "reviewer.md").exists())
        self.assertEqual(after_second, self.backups())
        self.assertIn(
            "# first edit",
            (self.skills_dir / ".backups" / first / "alpha" / "SKILL.md").read_text(encoding="utf-8"),
        )


# The fixture the tests below take by name, which pytest finds where the suite imports it.
__all__ = ["deployer"]


def test_the_deployer_fixture_starts_each_test_with_an_empty_home_and_a_bare_source(deployer: Deployment) -> None:
    assert list(deployer.home.iterdir()) == []
    assert sorted(path.name for path in deployer.source.iterdir()) == ["deploy-meta", "skills"]
    assert [deployer.root] * 2 == [deployer.home.parent, deployer.source.parent]
    deployer.make_source_json()
    deployer.make_skill("alpha", "Alpha")
    deployer.make_config()
    deployer.deploy_ok("--all")
    assert sorted(deployer.owned("skills")) == ["alpha"]


def test_a_deployment_and_everything_in_it_are_removed_when_its_block_ends() -> None:
    with deployment() as deployed:
        root = deployed.root
        deployed.make_source_json()
        deployed.make_skill("alpha", "Alpha")
        deployed.make_config()
        deployed.deploy_ok("--all")
        assert (deployed.skills_dir / "alpha" / "SKILL.md").is_file()
    assert not root.exists()


def test_a_failed_check_names_what_the_run_printed() -> None:
    with deployment() as deployed:
        deployed.make_source_json()
        deployed.make_config()
        with pytest.raises(AssertionError, match="Found 0 skills"):
            deployed.deploy_fails("--all", pattern="a refusal this run never prints")


def test_a_failed_check_shows_both_sides_of_its_comparison() -> None:
    # The root conftest.py names the harness to pytest's assertion rewriting, so its checks report the values compared.
    with deployment() as deployed:
        deployed.make_source_json()
        deployed.make_config()
        with pytest.raises(AssertionError, match=r"(?m)^assert 7 == 0$"):
            deployed.deploy_fails("--all", code=7, pattern="Found 0 skills")


class RefusalBeforeTheFirstWriteTests(DeployerTestCase):
    """Each path a deployment writes in each root, planted in a form the run must refuse, is refused before anything
    changes: by the dry run, and by the deployment with the home unchanged, never after the manifest commit."""

    RUN_ID = "20991231-000000-beef"
    REPLACE = "Replace it with a real directory after verifying its contents, then retry."
    SEE_BACKUPS = 'See "Backups" in docs/recovery.md.'

    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.make_agent("reviewer", "Review the change.")
        self.make_skill("alpha", "Alpha at {{HOME}}", ["HOME"], agent_deps=["reviewer"])
        self.make_config()
        self.deploy_ok("--all")
        # Each item edited, so the forced run replaces it and keeps its previous copy under .backups.
        self.items = {
            self.skills_dir: self.skills_dir / "alpha",
            self.agents_dir: self.agents_dir / "alpha",
            self.claude_agents_dir: self.claude_agents_dir / "reviewer.md",
        }
        for item in self.items.values():
            self.append(item / "SKILL.md" if item.is_dir() else item, "# edit\n")

    def name(self, root: Path) -> str:
        return root.relative_to(self.home).as_posix()

    def refused(self, *arguments: str, error: str, step: str) -> None:
        """The forced deployment, with arguments, is refused with the error line and its step, the home unchanged."""
        result = self.deploy_fails("--all", "--force", *arguments, pattern=re.escape(error))
        self.assert_refusal(result.output, error, step)

    @DENIABLE
    def deny_writes(self, folder: Path) -> Callable[[], None]:
        """Take away the right to create anything in folder, as an access control or an owner that is not this account
        would, and return what gives it back, which the test's end runs too while the folder is there."""

        def restore() -> None:
            if not folder.is_dir():
                return
            if platform_support.WINDOWS:
                subprocess.run(["icacls", str(folder), "/remove:d", EVERYONE], check=True, capture_output=True)
            else:
                folder.chmod(0o755)

        if platform_support.WINDOWS:
            subprocess.run(["icacls", str(folder), "/deny", f"{EVERYONE}:(AD,WD)"], check=True, capture_output=True)
        else:
            folder.chmod(0o555)
        self.addCleanup(restore)
        return restore

    def test_every_root_refuses_a_backups_folder_it_could_not_keep_a_copy_in(self) -> None:
        for root in self.items:
            backups = root / ".backups"
            shown = forward(backups)
            with self.subTest(root=self.name(root), form="a link"):
                target = self.root / "elsewhere" / self.name(root)
                target.mkdir(parents=True)
                make_directory_link(backups, target)
                for arguments in (("--dry-run",), ()):
                    self.refused(
                        *arguments,
                        error=f"ERROR: Backup path contains a symlink or junction: {shown}",
                        step=self.REPLACE,
                    )
                remove_directory_link(backups)
            with self.subTest(root=self.name(root), form="a file"):
                self.write(backups, "not a folder\n")
                for arguments in (("--dry-run",), ()):
                    self.refused(*arguments, error=f"ERROR: Backup path is not a directory: {shown}", step=self.REPLACE)
                backups.unlink()

    def test_every_root_refuses_a_backups_folder_it_cannot_write_before_the_first_change(self) -> None:
        for root in self.items:
            with self.subTest(root=self.name(root)):
                backups = root / ".backups"
                backups.mkdir()
                restore = self.deny_writes(backups)
                # The dry run asks the operating system, which on Windows does not tell it of an access list.
                previews = [] if platform_support.WINDOWS else [("--dry-run",)]
                if platform_support.WINDOWS:
                    self.deploy_ok("--all", "--force", "--dry-run")
                for arguments in (*previews, ()):
                    result = self.deploy_fails("--all", "--force", *arguments, pattern="Backup path is not writable")
                    # The line ends with the system's own reason, which each platform words its own way.
                    opening = f"ERROR: Backup path is not writable: {forward(backups)}: "
                    errors = [line for line in result.output.splitlines() if line.startswith(opening)]
                    self.assertEqual(1, len(errors), result.output)
                    self.assert_refusal(
                        result.output,
                        errors[0],
                        "Give your account write access to it, or replace it with a directory you own, then retry.",
                        self.SEE_BACKUPS,
                    )
                restore()
                backups.rmdir()

    def test_every_root_refuses_a_transient_backup_already_beside_its_item(self) -> None:
        for root, item in self.items.items():
            with self.subTest(root=self.name(root)):
                transient = root / transient_name(item.name)
                self.write(transient, "a stale copy\n")
                for arguments in (("--dry-run",), ()):
                    self.deploy_fails("--all", "--force", *arguments, pattern="transient backup already exists")
                transient.unlink()

    def test_every_root_refuses_this_runs_backups_folder_already_there(self) -> None:
        # A run draws an ID no folder under .backups names, so the folder this refuses is one made after the draw,
        # before the run's first write.
        real_draw, real_strftime = journal.new_run_id, time.strftime
        stamp, suffix = self.RUN_ID.rsplit("-", 1)

        def frozen(form: str, *rest: Any) -> str:
            return stamp if form == "%Y%m%d-%H%M%S" else real_strftime(form, *rest)

        for root in self.items:
            with self.subTest(root=self.name(root)):
                planted = root / ".backups" / self.RUN_ID
                before = tree_state(self.home)

                def draw_then_plant(paths: Paths, planted: Path = planted) -> str:
                    run_id = real_draw(paths)
                    planted.mkdir(parents=True)
                    return run_id

                with (
                    mock.patch("secrets.token_hex", return_value=suffix),
                    mock.patch("time.strftime", side_effect=frozen),
                    mock.patch.object(journal, "new_run_id", side_effect=draw_then_plant),
                ):
                    result = self.deploy_fails(
                        "--all",
                        "--force",
                        pattern=re.escape("ERROR: Permanent backup folder for this run already exists"),
                        changes_home="the test makes this run's backups folder once the run has drawn its ID",
                    )
                self.assert_refusal(
                    result.output,
                    f"ERROR: Permanent backup folder for this run already exists: {forward(planted)}",
                    "Move it out of the deployment root after checking its contents, then retry.",
                    self.SEE_BACKUPS,
                )
                planted.rmdir()
                (root / ".backups").rmdir()
                self.assertEqual(before, tree_state(self.home))

    def test_a_committed_run_whose_backups_folder_turns_unwritable_finishes_and_keeps_the_copy_beside_its_item(
        self,
    ) -> None:
        backups = self.skills_dir / ".backups"
        backups.mkdir()
        restore = self.deny_writes(backups)
        # The checks before the first change passed, as they do when the folder changes while the run is under way.
        with mock.patch("deployer.journal.check_backup_root"):
            result = self.deploy_ok("--all", "--force-item", "alpha")
        transient = self.skills_dir / transient_name("alpha")
        self.assertIn(f"alpha's previous copy is kept at {forward(transient)}", result.output)
        self.assertIn(f"Backup path is not writable: {forward(backups)}", result.output)
        # The committed run finished: the new copy stays, the displaced one is beside it, and neither the journal nor
        # the lock is left for the next run to stop on.
        self.assertNotIn("# edit", self.skill_text("alpha"))
        self.assertIn("# edit", (transient / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual([], list(self.paths.staging_root.iterdir()) if self.paths.staging_root.exists() else [])
        self.assertFalse(self.lock_dir.exists())
        restore()
        self.deploy_fails("--all", pattern="transient backup already exists")
