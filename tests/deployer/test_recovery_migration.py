from __future__ import annotations

import contextlib
import hashlib
import inspect
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, ClassVar, get_args, get_type_hints, override
from unittest import mock

import file_presence
from harness import (
    CHECKING_STEP,
    DEPLOY_COMMAND,
    FAILS_PARTWAY,
    RECOVERS,
    REPOSITORY_ROOT,
    SEE_RECOVERY_FAILED,
    ZERO_HASH,
    DeployerTestCase,
    Result,
    assert_recovery_previewed,
    backup_entry,
    delete_entry,
    forward,
    install_entry,
    journal_line,
    make_directory_link,
    manual_steps,
    previewed_recovery,
    tree_state,
)

from deployer import fsops, hashing, journal, manifest, names, pipeline, plan, platform_support, render
from deployer.errors import RECOVERY_STOPPED, RUN_COMMITTED, RUN_NOT_COMMITTED, DeployError
from deployer.kinds import KINDS
from deployer.names import deletion_name, transient_name
from deployer.paths import CANARY_MARKER, CANARY_MARKER_TEXT
from deployer.recovery_io import DISK, RecoveryIO

SEE_RECOVERY_BACKUPS = 'See "Backups" in docs/recovery.md.'
# Recovery's stop at a run beside a manifest it cannot read or cannot find, written out here rather than read from the
# deployer, so a changed line fails a test.
MANIFEST_UNDECIDED = (
    "  ERROR: The manifest is missing or cannot be read, so recovery cannot tell whether run {run_id} was committed."
)
# The refusal that ends a deployment whose recovery stopped, and its step, written out here for the same reason.
RECOVERY_FAILED = "ERROR: Recovery failed, so this deployment stopped before deploying anything."
RECONCILE_BY_HAND = f"Reconcile the run named above by hand, then rerun with --dry-run. {SEE_RECOVERY_FAILED}"
# The step after an exception the deployer has no message for, written out here for the same reason.
DEBUG_HINT = "Rerun with --debug to see the traceback."
# The step after a staging run that is a link, which recovery does not replay, written out here for the same reason.
LINKED_RUN_STEP = (
    "  Check what the link points to, remove the link, and reconcile the run by hand if what it pointed to held a "
    f"journal. {SEE_RECOVERY_FAILED}"
)
# The first bytes macOS writes in an AppleDouble sidecar on a FAT, exFAT, or SMB volume, written out so the deployer is
# held to the bytes macOS writes, not to the constant it uses.
SIDECAR_BYTES = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"
# The first bytes of a .DS_Store Finder wrote, written out for the same reason.
FINDER_BYTES = b"\x00\x00\x00\x01Bud1\x00\x00\x10\x00\x00\x00\x08\x00"
# The warning a rollback stops at for an installed copy holding what its hash leaves out, written out here so a changed
# line fails a test.
HOLDS_LEFT_OUT = "  WARNING: Cannot rollback install of alpha: it holds {}, which the deployer's comparison leaves out"


def undecided_steps(run: Path) -> list[str]:
    """The steps recovery gives for a run whose commit it cannot tell, beside a manifest missing or unreadable."""
    return [
        f"  Whether run {run.name} was committed cannot be told, since the manifest is missing or cannot be read: put "
        "the manifest back and rerun, or, if you know the run was committed, keep the copies it installed, and if "
        "it was not, put back the copies it replaced. A replaced copy sits beside its item as "
        f"<name>.deploying-bak; a retained backup is under .backups/{run.name}/ in the same root. {CHECKING_STEP}",
        manual_steps(run, committed=False)[1],
    ]


# The tests that check an ERROR line, or lines a caller passes, apart from the lines after them, each for its reason.
LINES_APART_ALLOWED = {
    "RecoveryBranchTests.assert_rollback_stopped": (
        "each line a caller passes is one recovery reports on its way through the run, a warning or a failed step's "
        "ERROR line, never a refusal's step; assert_unreconciled holds the run's refusal with its steps"
    ),
    "RecoveryFailureTests."
    "test_a_leftover_with_no_record_at_the_deletion_name_fails_no_later_rollback_or_finalization": (
        "the line held_leftover returns is the warning each run gives on its way past a leftover it cannot read, never "
        "a refusal's step: the run it is checked in succeeds"
    ),
    "CheckedRemovalTests.assert_stopped_with": (
        "each line a caller passes is a warning recovery reports on its way through the run, never a refusal's step; "
        "assert_unreconciled holds the run's refusal with its steps"
    ),
}


class Killed(BaseException):
    """The process ending at a point, which nothing in the deployer catches."""


# Every function fsops defines, as this module first finds it, so a test that has replaced one is told apart.
FSOPS_WRITERS = {
    name: function
    for name, function in inspect.getmembers(fsops, inspect.isfunction)
    if function.__module__ == fsops.__name__
}


class RecoveryTestCase(DeployerTestCase):
    """A deployer test of recovery, whose deployments are each held to the dry run's preview of their recovery.

    Before a deployment that meets interrupted runs, journal.pending_runs judges each, as the dry run would; after it,
    each run recovery reconciled must have been judged recoverable, each it retained not, and each WARNING line the
    preview recorded must be in the deployment's output. A deployment made while the test replaces one of fsops's own
    functions, to make a write fail while recovery acts, is not held to it: the preview never writes, so it cannot see
    such a failure (docs/recovery.md). Nor is one a test names in preview_differs, with why the preview cannot see what
    it injects; nor one whose preview fails, as the dry run would, before judging any run.
    """

    preview_differs = ""

    @override
    def deploy(self, *arguments: str, **options: Any) -> Result:
        writer_replaced = any(getattr(fsops, name) is not writer for name, writer in FSOPS_WRITERS.items())
        if (
            writer_replaced
            or self.preview_differs
            or "--dry-run" in arguments
            or options.get("home") not in (None, self.home)
        ):
            return super().deploy(*arguments, **options)
        previewed = previewed_recovery(self.paths)
        result = super().deploy(*arguments, **options)
        assert_recovery_previewed(self.paths, previewed, result.output)
        return result

    def deployed(self, *skills: tuple[str, str]) -> None:
        self.make_source_json()
        for name, content in skills:
            self.make_skill(name, content)
        self.make_config()
        self.deploy_ok("--all")

    def write_journal(self, run_id: str, *entries: dict[str, Any]) -> Path:
        path = self.staging_run(run_id) / "journal.jsonl"
        self.write(path, "".join(journal_line(entry) for entry in entries))
        return path

    def assert_unreconciled(self, output: str, journal_file: Path, committed: bool) -> None:
        """Recovery's refusal of a run it could not reconcile, followed at once by the manual steps for the run."""
        self.assert_refusal(
            output,
            f"  ERROR: Recovery has unreconciled entries. Journal retained at: {forward(journal_file)}",
            *manual_steps(journal_file.parent, committed),
        )

    def assert_recovery_stopped(self, output: str) -> None:
        """The refusal that ends a deployment whose recovery stopped, followed at once by its step."""
        self.assert_refusal(output, RECOVERY_FAILED, RECONCILE_BY_HAND)

    def commit(self, run_id: str) -> None:
        data = self.manifest()
        data["last_run_id"] = run_id
        self.write_manifest(data)

    def sentinel(self) -> Path:
        path = self.home / ".claude" / "sentinel" / "data.txt"
        self.write(path, "precious data\n")
        return path


class RecoveryTests(RecoveryTestCase):
    def test_unknown_include_leaves_pending_journal_and_home_untouched(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        original = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / "alpha.deploying-bak")
        self.write(self.skills_dir / "alpha" / "SKILL.md", "interrupted replacement\n")
        replacement = hashing.hash_path(self.skills_dir / "alpha")
        self.write_journal(
            "20260101-000000-fake",
            backup_entry("alpha", original),
            install_entry("alpha", replacement),
        )
        self.sentinel()
        (self.home / CANARY_MARKER).write_bytes(CANARY_MARKER_TEXT)
        for arguments in ((), ("--dry-run",), ("--canary-home", str(self.home))):
            with self.subTest(arguments=arguments):
                result = self.deploy_fails(
                    "--all", *arguments, "--include", "missing", code=2, pattern="--include names no bundle or skill"
                )
                self.assertEqual(
                    "\nERROR: --include names no bundle or skill in this source: missing\n"
                    f"Run '{DEPLOY_COMMAND} --help' for usage.\n\n",
                    result.output,
                )
        recovered = self.deploy_ok("--all")
        self.assertIn("Recovering uncommitted run 20260101-000000-fake (rolling back)...", recovered.output)
        self.assertIn("Alpha content", self.skill_text("alpha"))

    def test_unknown_forced_item_leaves_pending_journal_and_home_untouched(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        original = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / "alpha.deploying-bak")
        self.write(self.skills_dir / "alpha" / "SKILL.md", "interrupted replacement\n")
        replacement = hashing.hash_path(self.skills_dir / "alpha")
        self.write_journal(
            "20260101-000000-fake",
            backup_entry("alpha", original),
            install_entry("alpha", replacement),
        )
        self.sentinel()
        expected = (
            "\nERROR: --force-item names 'gamma', which this run does not install.\n"
            f"Name one of: alpha.\nRun '{DEPLOY_COMMAND} --help' for usage.\n\n"
        )
        for arguments in (("--all",), (), ("--all", "--dry-run"), ("--dry-run",)):
            with self.subTest(arguments=arguments):
                result = self.deploy_fails(*arguments, "--force-item", "gamma", code=2, pattern="--force-item names")
                self.assertEqual(expected, result.output)
        recovered = self.deploy_ok("--all")
        self.assertIn("Recovering uncommitted run 20260101-000000-fake (rolling back)...", recovered.output)
        self.assertIn("Alpha content", self.skill_text("alpha"))

    def test_uncommitted_journal_rolls_back(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        original = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / "alpha.deploying-bak")
        self.write(self.skills_dir / "alpha" / "SKILL.md", "corrupted content\n")
        corrupted = hashing.hash_path(self.skills_dir / "alpha")
        self.write(
            self.staging_run("20260101-000000-fake") / "journal.jsonl",
            journal_line(
                {
                    "op": "backup",
                    "item": "alpha",
                    "from": "skills/alpha",
                    "to": "skills/alpha.deploying-bak",
                    "retain": False,
                    "backup_hash": original,
                }
            )
            + journal_line(
                {
                    "op": "install",
                    "item": "alpha",
                    "from": "staging/alpha",
                    "to": "skills/alpha",
                    "staged_hash": corrupted,
                }
            ),
        )
        result = self.deploy_ok("--all")
        self.assertIn("Recovering uncommitted run 20260101-000000-fake (rolling back)...", result.output)
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertNotIn("corrupted", self.skill_text("alpha"))
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())

    def test_a_rollback_that_restored_the_replaced_copy_finishes_the_installed_copys_deletion_leftover(self) -> None:
        # An earlier rollback's deletion of the installed copy failed partway and left part of it under the deletion
        # name, and that rollback then put the replaced copy back. The next rollback finds the replaced copy at alpha
        # with no backup beside it, and finishes the deletion the earlier one left, against the record it journaled.
        self.deployed(("alpha", "Alpha content"))
        original = hashing.hash_path(self.skills_dir / "alpha")
        leftover = self.skills_dir / deletion_name("alpha")
        part = "part of the copy the run installed\n"
        self.write(leftover / "notes.md", part)
        run = "20260101-000000-restored"
        recorded = delete_entry("alpha", {"SKILL.md": ZERO_HASH, "notes.md": hashing.file_hash(part.encode())})
        self.write_journal(run, backup_entry("alpha", original), install_entry("alpha", ZERO_HASH), recorded)
        result = self.deploy_ok("--all")
        self.assertIn(f"Recovering uncommitted run {run} (rolling back)...\n  Recovery complete.", result.output)
        self.assertNotIn("WARNING", result.output)
        self.assertFalse(leftover.exists())
        self.assertIn("Alpha content", self.skill_text("alpha"))

    def test_a_rollback_killed_partway_through_deleting_the_installed_copy_is_finished_by_the_next(self) -> None:
        # The rollback deletes what the run installed. A kill partway through that deletion leaves part of the copy,
        # which matches neither hash where the copy stood; under its deletion name the next rollback finishes it.
        self.deployed(("alpha", "Alpha content"))
        original = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / transient_name("alpha"))
        self.write(self.skills_dir / "alpha" / "SKILL.md", "interrupted replacement\n")
        self.write(self.skills_dir / "alpha" / "notes.md", "a second file\n")
        replacement = hashing.hash_path(self.skills_dir / "alpha")
        run = "20260101-000000-kill"
        self.write_journal(run, backup_entry("alpha", original), install_entry("alpha", replacement))
        real_remove_file = fsops.remove_file

        def killed_partway(path: Path) -> None:
            # The copy is deleted file by file at its deletion name, SKILL.md first.
            if path == self.skills_dir / deletion_name("alpha") / "notes.md":
                raise Killed
            real_remove_file(path)

        with mock.patch.object(fsops, "remove_file", side_effect=killed_partway), self.assertRaises(Killed):
            journal.recover_incomplete(self.paths)
        result = self.deploy_ok("--all")
        self.assertIn(f"Recovering uncommitted run {run} (rolling back)...\n  Recovery complete.", result.output)
        self.assertNotIn("WARNING", result.output)
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertEqual(["alpha"], sorted(child.name for child in self.skills_dir.iterdir() if child.name[0] != "."))
        self.assertFalse((self.skills_dir / deletion_name("alpha")).exists())

    def assert_adapter_journal_rolls_back(self, staging_label: str) -> None:
        self.deployed(("alpha", "Alpha content"))
        original = hashing.hash_path(self.agents_dir / "alpha")
        (self.agents_dir / "alpha").rename(self.agents_dir / "alpha.deploying-bak")
        self.write(self.agents_dir / "alpha" / "SKILL.md", "corrupted adapter\n")
        corrupted = hashing.hash_path(self.agents_dir / "alpha")
        self.write(
            self.staging_run("20260101-000000-adapter") / "journal.jsonl",
            journal_line(
                {
                    "op": "backup",
                    "root": "agents",
                    "item": "alpha",
                    "from": "agents/alpha",
                    "to": "agents/alpha.deploying-bak",
                    "retain": False,
                    "backup_hash": original,
                }
            )
            + journal_line(
                {
                    "op": "install",
                    "root": "agents",
                    "item": "alpha",
                    "from": f"{staging_label}/alpha",
                    "to": "agents/alpha",
                    "staged_hash": corrupted,
                }
            ),
        )
        result = self.deploy_ok("--all")
        self.assertIn("Recovering uncommitted run 20260101-000000-adapter (rolling back)...", result.output)
        self.assertNotIn("corrupted", (self.agents_dir / "alpha" / "SKILL.md").read_text(encoding="utf-8"))
        self.assertFalse((self.agents_dir / "alpha.deploying-bak").exists())

    def test_uncommitted_runtime_adapter_journal_rolls_back_across_roots(self) -> None:
        self.assert_adapter_journal_rolls_back("staging/.agent-adapters")

    def test_runtime_adapter_journal_from_before_the_staging_labels_matched_the_tree_still_rolls_back(self) -> None:
        self.assert_adapter_journal_rolls_back("staging-adapters")

    def test_runtime_adapter_journal_from_before_the_adapter_rename_still_rolls_back(self) -> None:
        self.assert_adapter_journal_rolls_back("staging-wrappers")

    def test_an_entry_or_a_manifest_the_json_writer_refuses_is_a_deploy_error_naming_its_file(self) -> None:
        # validate_recorded_paths keeps such a path out before the first write; whatever is left is a DeployError,
        # which the run's journaled recovery handles, and the file is left as it was.
        record = journal.Journal(self.home / "journal.jsonl", "20260101-000000-label")
        record.create()
        with self.assertRaisesRegex(
            DeployError, r"^ERROR: Cannot write the journal .*journal\.jsonl: .*lone surrogate"
        ):
            record.install("claude", "alpha \udcff", ZERO_HASH)
        self.assertEqual(b"", (self.home / "journal.jsonl").read_bytes())
        self.assertEqual([], record.entries)
        recorded = manifest.Manifest(self.home / "manifest.json", {"manifest_version": 1, "sources": {}})
        recorded.data["sources"]["checkout"] = {"source_dir": "/home/you/caf\udce9"}
        with self.assertRaisesRegex(
            DeployError, r"^ERROR: Cannot write the manifest .*manifest\.json: .*lone surrogate"
        ):
            recorded.save()
        self.assertFalse((self.home / "manifest.json").exists())

    def test_the_manifest_is_written_two_space_indented_in_its_keys_order_escaped_past_ascii(self) -> None:
        # A user diffs the manifest between runs, and recovery's reader is not its only reader, so its bytes are fixed.
        recorded = manifest.Manifest(self.home / "manifest.json", {"manifest_version": 0, "sources": {}})
        recorded.data["sources"]["test/skills"] = {"source_dir": "C:/caf\u00e9", "skills": {"alpha": {"hash": "0"}}}
        recorded.save()
        self.assertEqual(
            b'{\n  "manifest_version": %d,\n  "sources": {\n    "test/skills": {\n' % manifest.MANIFEST_VERSION
            + b'      "source_dir": "C:/caf\\u00e9",\n'
            + b'      "skills": {\n        "alpha": {\n          "hash": "0"\n        }\n      }\n    }\n  }\n}\n',
            (self.home / "manifest.json").read_bytes(),
        )

    def test_journal_staging_labels_name_the_staging_tree(self) -> None:
        # A reader of journal.jsonl during manual recovery finds a staged item where its "from" says: the run's
        # staging directory, with adapters and Claude Code agents in their own folders of it.
        run_id = "20260101-000000-label"
        record = journal.Journal(self.home / "journal.jsonl", run_id)
        record.create()
        record.install("claude", "alpha", ZERO_HASH)
        record.install("agents", "alpha", ZERO_HASH)
        record.install("claude-agents", "reviewer.md", ZERO_HASH)
        text = (self.home / "journal.jsonl").read_text(encoding="utf-8")
        entries = [json.loads(line) for line in text.splitlines()]
        self.assertEqual(
            ["staging/alpha", "staging/.agent-adapters/alpha", "staging/.claude-agents/reviewer.md"],
            [entry["from"] for entry in entries],
        )
        self.assertTrue(all(journal.valid_entry(entry, run_id) for entry in entries))
        staging = self.home / "staging-run"
        render.Staged(
            skills={"alpha": {"SKILL.md": b"a"}}, adapters={"alpha": {"SKILL.md": b"b"}}, agents={"reviewer.md": b"c"}
        ).write(staging)
        self.assertEqual({"alpha", ".agent-adapters", ".claude-agents"}, {path.name for path in staging.iterdir()})
        self.assertTrue((staging / ".agent-adapters" / "alpha" / "SKILL.md").is_file())
        self.assertTrue((staging / ".claude-agents" / "reviewer.md").is_file())

    def test_journals_written_with_earlier_staging_labels_stay_valid(self) -> None:
        run_id = "20260101-000000-label"
        adapter = {"op": "install", "root": "agents", "item": "alpha", "to": "agents/alpha", "staged_hash": ZERO_HASH}
        agent = {
            "op": "install",
            "root": "claude-agents",
            "item": "reviewer.md",
            "to": "claude-agents/reviewer.md",
            "staged_hash": ZERO_HASH,
        }
        for label in ("staging-adapters", "staging-wrappers"):
            self.assertTrue(journal.valid_entry({**adapter, "from": f"{label}/alpha"}, run_id), label)
        self.assertTrue(journal.valid_entry({**agent, "from": "staging-claude-agents/reviewer.md"}, run_id))
        self.assertFalse(journal.valid_entry({**adapter, "from": "staging-other/alpha"}, run_id))
        self.assertFalse(journal.valid_entry({**adapter, "from": "staging/.claude-agents/alpha"}, run_id))
        self.assertFalse(journal.valid_entry({**agent, "from": "staging-wrappers/reviewer.md"}, run_id))
        self.assertFalse(
            journal.valid_entry(
                {**adapter, "root": "claude", "from": "staging-wrappers/alpha", "to": "skills/alpha"}, run_id
            )
        )

    def test_apply_time_failure_rolls_back_the_current_journal_immediately(self) -> None:
        self.deployed(("alpha", "Original alpha"), ("obsolete", "Original obsolete"))
        self.remove_skill("obsolete")
        self.make_skill("alpha", "Updated alpha")
        real_move = fsops.move

        def failing_move(source: Path, destination: Path) -> None:
            if "staging" in source.parts and source.name == "alpha" and destination == self.skills_dir / "alpha":
                raise OSError("synthetic install move failure")
            real_move(source, destination)

        with mock.patch("deployer.fsops.move", side_effect=failing_move):
            result = self.deploy_fails("--all", pattern="reconciling the current journal")
        self.assertIn("synthetic install move failure", result.output)
        self.assertIn("Original alpha", self.skill_text("alpha"))
        self.assertIn("Original obsolete", self.skill_text("obsolete"))
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertFalse((self.skills_dir / "obsolete.deploying-bak").exists())
        self.assertIn("alpha", self.owned("skills"))
        self.assertIn("obsolete", self.owned("skills"))
        self.assertFalse((self.home / ".claude" / "deployer" / ".deploy.lock.d").exists())

    def test_malformed_journal_blocks_deployment_and_is_retained(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        journal = self.staging_run("20260101-000000-bad1") / "journal.jsonl"
        self.write(journal, '{"op":"backup","item":"alpha","from":"skills/alpha","to":"skills/alpha.deploying-bak"\n')
        self.deploy_fails("--all", pattern="Malformed journal entry in run 20260101-000000-bad1")
        self.assertTrue(journal.is_file())

    def test_both_missing_state_blocks_rollback(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha content")
        self.make_config()
        # A first deployment saves the empty manifest before its journal.
        self.write_manifest(dict(manifest.empty(self.manifest_file).data))
        journal = self.staging_run("20260101-000000-gone") / "journal.jsonl"
        self.write(
            journal,
            journal_line(
                {
                    "op": "backup",
                    "item": "alpha",
                    "from": "skills/alpha",
                    "to": "skills/alpha.deploying-bak",
                    "retain": False,
                    "backup_hash": ZERO_HASH,
                }
            )
            + journal_line(
                {
                    "op": "install",
                    "item": "alpha",
                    "from": "staging/alpha",
                    "to": "skills/alpha",
                    "staged_hash": ZERO_HASH,
                }
            ),
        )
        result = self.deploy_fails("--all", pattern="Both alpha and backup are missing during rollback")
        self.assertIn("ERROR: Recovery failed, so this deployment stopped before deploying anything.", result.output)
        self.assertTrue(journal.is_file())
        self.assertFalse((self.home / ".claude" / "deployer" / ".deploy.lock.d").exists())

    def test_committed_recovery_retains_backup_when_install_is_missing(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        run_id = self.manifest()["last_run_id"]
        original = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / "alpha.deploying-bak")
        journal = self.staging_run(run_id) / "journal.jsonl"
        self.write(
            journal,
            journal_line(
                {
                    "op": "backup",
                    "item": "alpha",
                    "from": "skills/alpha",
                    "to": "skills/alpha.deploying-bak",
                    "retain": False,
                    "backup_hash": original,
                }
            )
            + journal_line(
                {
                    "op": "install",
                    "item": "alpha",
                    "from": "staging/alpha",
                    "to": "skills/alpha",
                    "staged_hash": ZERO_HASH,
                }
            ),
        )
        result = self.deploy_fails("--all", pattern="Install verification failed")
        self.assertTrue((self.skills_dir / "alpha.deploying-bak" / "SKILL.md").is_file())
        self.assertTrue(journal.is_file())
        # Both of the stop's ERROR lines go to the error stream, as every ERROR line recovery prints does.
        self.assertEqual(
            [
                "  ERROR: Install verification failed. Retaining all backups and journal.",
                f"  ERROR: Recovery has unreconciled entries. Journal retained at: {forward(journal)}",
            ],
            [line for line in result.stderr.splitlines() if line.startswith("  ERROR: ")],
        )

    def test_unknown_journal_operation_is_rejected(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        journal = self.staging_run("20260101-000000-unk1") / "journal.jsonl"
        self.write(journal, journal_line({"op": "unknown", "item": "victim"}))
        self.deploy_fails("--all", pattern="Malformed journal entry")
        self.assertTrue(journal.is_file())

    def test_journal_path_traversal_is_blocked(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        sentinel = self.sentinel()
        self.write(
            self.staging_run("20260101-000000-trav") / "journal.jsonl",
            journal_line(
                {
                    "op": "install",
                    "item": "../sentinel",
                    "from": "staging/../sentinel",
                    "to": "skills/../sentinel",
                    "staged_hash": ZERO_HASH,
                }
            ),
        )
        self.deploy_fails("--all", pattern="Malformed journal entry")
        self.assertEqual("precious data\n", sentinel.read_text(encoding="utf-8"))

    def test_journal_backslash_traversal_is_blocked(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        sentinel = self.sentinel()
        self.write(
            self.staging_run("20260101-000000-bslash") / "journal.jsonl",
            journal_line(
                {
                    "op": "install",
                    "item": "..\\sentinel",
                    "from": "staging/..\\sentinel",
                    "to": "skills/..\\sentinel",
                    "staged_hash": ZERO_HASH,
                }
            ),
        )
        self.deploy_fails("--all", pattern="Malformed journal entry")
        self.assertTrue(sentinel.is_file())

    def test_journal_backup_destination_backslash_traversal_is_blocked(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        sentinel = self.sentinel()
        journal = self.staging_run("20260101-000000-bdest") / "journal.jsonl"
        self.write(
            journal,
            journal_line(
                {
                    "op": "backup",
                    "item": "alpha",
                    "from": "skills/alpha",
                    "to": "skills/alpha.deploying-bak",
                    "retain": True,
                    "backup_hash": hashing.hash_path(self.skills_dir / "alpha"),
                    "backup_dest": "..\\sentinel",
                }
            ),
        )
        self.deploy_fails("--all", pattern="Malformed journal entry")
        self.assertEqual("precious data\n", sentinel.read_text(encoding="utf-8"))
        self.assertTrue(journal.is_file())

    def test_a_committed_run_whose_permanent_backup_folder_is_a_junction_keeps_the_copy_beside_its_item(
        self,
    ) -> None:
        self.deployed(("alpha", "Alpha content"))
        run_id = "20260101-000000-junction"
        sentinel = self.sentinel()
        backup_hash = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / "alpha.deploying-bak")
        (self.skills_dir / ".backups").mkdir()
        make_directory_link(self.skills_dir / ".backups" / run_id, sentinel.parent)
        data = self.manifest()
        data["last_run_id"] = run_id
        self.write_manifest(data)
        self.write(
            self.staging_run(run_id) / "journal.jsonl",
            journal_line(
                {
                    "op": "backup",
                    "item": "alpha",
                    "from": "skills/alpha",
                    "to": "skills/alpha.deploying-bak",
                    "retain": True,
                    "backup_hash": backup_hash,
                    "backup_dest": f".backups/{run_id}/alpha",
                }
            ),
        )
        # Recovery finishes the committed run without moving anything through the junction, and the copy the run
        # replaced stays beside its item, so the deployment then refuses alpha until the user moves it.
        result = self.deploy_fails(
            "--all",
            pattern="transient backup already exists",
            changes_home="recovery completes the committed run and removes its journal",
        )
        self.assertIn("Backup path contains a symlink or junction", result.output)
        self.assertIn("alpha's previous copy is kept at", result.output)
        self.assertIn("Recovery complete.", result.output)
        self.assertEqual("precious data\n", sentinel.read_text(encoding="utf-8"))
        self.assertTrue((self.skills_dir / "alpha.deploying-bak" / "SKILL.md").is_file())
        self.assertFalse((self.home / ".claude" / "deployer" / "staging" / run_id / "journal.jsonl").exists())


def denied(path: Path) -> PermissionError:
    """What Windows raises when another program, such as an antivirus scanner or an editor, holds a file open."""
    return PermissionError(13, "Access is denied", str(path))


def failing_at(
    function: str, path: Path, module: str = "deployer.fsops", error: Exception | None = None
) -> mock._patch[mock.MagicMock | mock.AsyncMock]:
    """Patch one function so it raises error, by default the PermissionError of a held file, for one path and behaves
    normally for every other."""
    owner = {"deployer.fsops": fsops, "deployer.hashing": hashing}[module]
    real = getattr(owner, function)

    def fail(target: Path, *rest: object) -> object:
        if target == path:
            raise denied(path) if error is None else error
        return real(target, *rest)

    return mock.patch(f"{module}.{function}", side_effect=fail)


def path_method_failing_at(method: str, path: Path) -> mock._patch[mock.MagicMock | mock.AsyncMock]:
    real = getattr(Path, method)

    def fail(self: Path, *rest: object, **options: object) -> object:
        if self == path:
            raise denied(path)
        return real(self, *rest, **options)

    return mock.patch.object(Path, method, autospec=True, side_effect=fail)


class RecoveryFailureTests(RecoveryTestCase):
    """An OSError during recovery fails the step it hit, names the run and the path, and lets later runs recover."""

    HELD = "20260101-000000-held"
    NEXT = "20260101-000001-next"

    def later_run(self) -> Path:
        """A run sorted after the failing one, whose rollback has nothing to undo, so it always recovers."""
        self.write_journal(self.NEXT, install_entry("ghost", ZERO_HASH))
        return self.staging_run(self.NEXT)

    def rolled_back_fixture(self) -> Path:
        """An uncommitted run that replaced alpha; rolling it back removes the new copy and restores the old one."""
        self.deployed(("alpha", "Alpha content"))
        original = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / "alpha.deploying-bak")
        self.write(self.skills_dir / "alpha" / "SKILL.md", "installed by the interrupted run\n")
        installed = hashing.hash_path(self.skills_dir / "alpha")
        return self.write_journal(self.HELD, backup_entry("alpha", original), install_entry("alpha", installed))

    def committed_fixture(self, retain: bool) -> Path:
        """A committed run that replaced alpha and was interrupted before it cleared or kept the previous copy."""
        self.deployed(("alpha", "Alpha content"))
        self.write(self.skills_dir / "alpha.deploying-bak" / "SKILL.md", "previous alpha\n")
        backup_hash = hashing.hash_path(self.skills_dir / "alpha.deploying-bak")
        installed = hashing.hash_path(self.skills_dir / "alpha")
        self.commit(self.HELD)
        return self.write_journal(
            self.HELD, backup_entry("alpha", backup_hash, retain, self.HELD), install_entry("alpha", installed)
        )

    def assert_recovery_failed(self, result_output: str, path: Path, committed: bool = False) -> None:
        """The run's failure at path named, and the manual steps for it: right after that line when its journal
        failed, which stops the run there, and after the refusal of the entries it could not reconcile when one of
        its items did."""
        run = self.staging_run(self.HELD)
        failure = f"  ERROR: Recovery of run {self.HELD} failed at {forward(path)}: Access is denied"
        self.assert_lines(result_output, f"Recovering uncommitted run {self.NEXT} (rolling back)...", failure)
        journal_file = run / "journal.jsonl"
        if path == journal_file:
            self.assert_refusal(result_output, failure, *manual_steps(run, committed))
        else:
            self.assert_unreconciled(result_output, journal_file, committed)
        self.assert_recovery_stopped(result_output)
        self.assertNotIn("Traceback", result_output)
        self.assertTrue((run / "journal.jsonl").is_file())
        self.assertFalse((self.home / ".claude" / "deployer" / "staging" / self.NEXT).exists())
        self.assertFalse(self.lock_dir.exists())

    def test_a_held_installed_copy_fails_its_rollback_step_only(self) -> None:
        self.rolled_back_fixture()
        self.later_run()
        alpha = self.skills_dir / "alpha"
        # The installed copy is deleted under its deletion name, and Windows refuses to rename a folder holding a file
        # another program has open, so the held copy stays whole where it was installed.
        with failing_at("move", alpha):
            result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        self.assert_recovery_failed(result.output, alpha)
        self.assert_lines(result.output, "  WARNING: Both alpha and alpha.deploying-bak exist during rollback")
        self.assertTrue((self.skills_dir / "alpha.deploying-bak" / "SKILL.md").is_file())

    def test_an_unreadable_installed_copy_fails_its_rollback_step_only(self) -> None:
        self.rolled_back_fixture()
        self.later_run()
        alpha = self.skills_dir / "alpha"
        with failing_at("hash_path", alpha, "deployer.hashing"):
            result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        self.assert_recovery_failed(result.output, alpha)

    def test_a_held_transient_backup_is_left_named_and_completes_a_committed_run(self) -> None:
        journal_file = self.committed_fixture(retain=False)
        self.later_run()
        transient = self.skills_dir / "alpha.deploying-bak"
        # The run is committed, so a copy it cannot delete stays beside its item, named, and the journal is cleared;
        # the deployment that follows recovery then refuses alpha until the copy is gone, as for any stale backup. A
        # copy is deleted under its deletion name, and Windows refuses to rename a folder holding a file another
        # program has open, so the held copy stays whole.
        with failing_at("move", transient):
            result = self.deploy_fails("--all", pattern="transient backup already exists", changes_home=RECOVERS)
        self.assert_lines(
            result.output,
            f"Recovering committed run {self.HELD} (completing finalization)...",
            f"  WARNING: alpha's previous copy could not be deleted, so it stays at {forward(transient)}: Access is "
            f"denied. Delete it once nothing holds it open. {SEE_RECOVERY_BACKUPS}",
            "  Recovery complete.",
        )
        self.assertNotIn("Recovery failed", result.output)
        self.assertFalse(journal_file.exists())
        self.assertTrue((transient / "SKILL.md").is_file())
        self.assertFalse(self.lock_dir.exists())

    def test_a_held_copy_at_its_deletion_name_is_left_named_and_completes_a_committed_run(self) -> None:
        # The copy was renamed to its deletion name, and deleting it there failed: the run is committed, so what is
        # left stays there, named whole, and the journal is cleared.
        journal_file = self.committed_fixture(retain=False)
        deletion = self.skills_dir / deletion_name("alpha")
        with failing_at("remove_file", deletion / "SKILL.md"):
            result = self.deploy_ok("--all")
        self.assert_lines(
            result.output,
            f"Recovering committed run {self.HELD} (completing finalization)...",
            "  WARNING: alpha's previous copy could not be deleted, so what is left of it stays at "
            f"{forward(deletion)}: Access is denied. Delete it once nothing holds it open. {SEE_RECOVERY_BACKUPS}",
            "  Recovery complete.",
        )
        self.assertFalse(journal_file.exists())
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertTrue((deletion / "SKILL.md").is_file())

    def test_a_leftover_with_no_record_at_the_deletion_name_fails_no_later_rollback_or_finalization(self) -> None:
        # What a finished run's deletion left at the deletion name, its journal cleared, has no record of what it held,
        # so it is never deleted unread: it is named each time a later run meets it, and that run deletes its own copy
        # under a spare deletion name, so the leftover holds up no run, however many follow.
        self.deployed(("alpha", "Alpha content"))
        deletion, named = self.held_leftover()
        transient = self.skills_dir / transient_name("alpha")
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                original = hashing.hash_path(self.skills_dir / "alpha")
                (self.skills_dir / "alpha").rename(transient)
                self.write(self.skills_dir / "alpha" / "SKILL.md", "installed by the interrupted run\n")
                installed = hashing.hash_path(self.skills_dir / "alpha")
                run = f"20260101-00000{attempt}-roll"
                self.write_journal(run, backup_entry("alpha", original), install_entry("alpha", installed))
                result = self.deploy_ok("--all")
                self.assert_lines(
                    result.output, f"Recovering uncommitted run {run} (rolling back)...", named, "  Recovery complete."
                )
                self.assertIn("Alpha content", self.skill_text("alpha"))
                self.assertFalse(transient.exists())
                self.assertTrue((deletion / "SKILL.md").is_file())
        # A deployment's own finalization deletes the unkept copy it replaced under a spare deletion name, beside the
        # same leftover.
        self.make_skill("alpha", "Updated alpha")
        result = self.deploy_ok("--all")
        self.assert_lines(result.output, named)
        self.assertIn("Updated alpha", self.skill_text("alpha"))
        self.assertFalse(transient.exists())
        self.assertTrue((deletion / "SKILL.md").is_file())

    def held_leftover(self) -> tuple[Path, str]:
        """A leftover at alpha's deletion name from a finished run's deletion a held file stopped, which no journal
        records, and the warning that names it, which every later run that meets it gives."""
        deletion = self.skills_dir / deletion_name("alpha")
        self.write(deletion / "SKILL.md", "left by a deletion a held file stopped\n")
        return deletion, (
            f"  WARNING: What is left of a copy of alpha the deployer was deleting stays at {forward(deletion)}: no "
            f"record of what it held remains, so it is not deleted. Move out of it anything you want to keep, then "
            f"delete {forward(deletion)}. {SEE_RECOVERY_BACKUPS}"
        )

    def deletion_stopped_partway(
        self, deletion: Path, fault: BaseException
    ) -> mock._patch[mock.MagicMock | mock.AsyncMock]:
        """Stop the first deletion of a copy under a spare deletion name, beside the leftover at deletion, by fault once
        its SKILL.md is gone: the copy is deleted there file by file, SKILL.md first."""
        real_remove_file = fsops.remove_file
        stopped: list[Path] = []

        def remove_file(path: Path) -> None:
            if not stopped and path.name == "notes.md" and path.parent.name.startswith(f"{deletion.name}."):
                stopped.append(path)
                raise fault
            real_remove_file(path)

        return mock.patch.object(fsops, "remove_file", side_effect=remove_file)

    def assert_no_spare_deletion_names(self) -> None:
        spares = [child.name for child in self.skills_dir.iterdir() if child.name.startswith(".alpha.deploying-del.")]
        self.assertEqual([], spares)

    def replaced_by_an_uncommitted_run(self) -> str:
        """An uncommitted run that replaced alpha with a copy of two files, so a deletion stopped after the first leaves
        part of it, and returns the run."""
        original = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / transient_name("alpha"))
        self.write(self.skills_dir / "alpha" / "SKILL.md", "installed by the interrupted run\n")
        self.write(self.skills_dir / "alpha" / "notes.md", "a second file\n")
        self.write_journal(
            self.HELD,
            backup_entry("alpha", original),
            install_entry("alpha", hashing.hash_path(self.skills_dir / "alpha")),
        )
        return self.HELD

    def assert_rollback_stopped_beside_a_held_leftover_is_finished(self, fault: BaseException) -> None:
        # A rollback deletes what the run installed. While the leftover at the deletion name is held, the copy takes a
        # spare deletion name, so a deletion stopped partway leaves nothing at alpha that recovery would judge by its
        # hash, and the next run finishes the rollback, with the leftover still held.
        self.deployed(("alpha", "Alpha content"))
        deletion, named = self.held_leftover()
        run = self.replaced_by_an_uncommitted_run()
        alpha = self.skills_dir / "alpha"
        with self.deletion_stopped_partway(deletion, fault), contextlib.suppress(Killed):
            journal.recover_incomplete(self.paths)
        # Nothing of the installed copy is left at alpha, where recovery would judge it by its hash.
        self.assertFalse((alpha / "notes.md").exists())
        result = self.deploy_ok("--all")
        self.assert_lines(result.output, f"Recovering uncommitted run {run} (rolling back)...", named)
        self.assertIn("  Recovery complete.", result.output)
        self.assertNotIn("hash mismatch", result.output)
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertFalse((self.skills_dir / transient_name("alpha")).exists())
        self.assertTrue((deletion / "SKILL.md").is_file())
        self.assert_no_spare_deletion_names()
        # The leftover has no record, so the next run that deletes a copy of alpha names it again and keeps it; once
        # the user deletes it, as the warning says, no run names it.
        self.make_skill("alpha", "Updated alpha")
        result = self.deploy_ok("--all")
        self.assert_lines(result.output, named)
        self.assertTrue((deletion / "SKILL.md").is_file())
        shutil.rmtree(deletion)
        self.make_skill("alpha", "Alpha once more")
        result = self.deploy_ok("--all")
        self.assertNotIn("WARNING", result.output)
        self.assert_no_spare_deletion_names()

    def test_a_rollback_whose_deletion_fails_partway_beside_a_held_leftover_is_finished_by_the_next(self) -> None:
        self.assert_rollback_stopped_beside_a_held_leftover_is_finished(denied(self.skills_dir / "alpha"))

    def test_a_rollback_killed_partway_through_its_deletion_beside_a_held_leftover_is_finished_by_the_next(
        self,
    ) -> None:
        self.assert_rollback_stopped_beside_a_held_leftover_is_finished(Killed())

    def test_an_unkept_backup_killed_partway_through_its_deletion_beside_a_held_leftover_is_not_kept(self) -> None:
        # Finalization deletes the copy the run replaced and does not keep. While the leftover at the deletion name is
        # held, the copy takes a spare deletion name, so a kill partway leaves nothing at alpha.deploying-bak that
        # recovery would judge by its hash as a change made after the plan and keep under .backups.
        self.deployed(("alpha", "Alpha content"))
        deletion, named = self.held_leftover()
        transient = self.skills_dir / transient_name("alpha")
        self.write(transient / "SKILL.md", "previous alpha\n")
        self.write(transient / "notes.md", "a second file\n")
        self.commit(self.HELD)
        journal_file = self.write_journal(
            self.HELD,
            backup_entry("alpha", hashing.hash_path(transient), False, self.HELD),
            install_entry("alpha", hashing.hash_path(self.skills_dir / "alpha")),
        )
        with self.deletion_stopped_partway(deletion, Killed()), self.assertRaises(Killed):
            journal.recover_incomplete(self.paths)
        result = self.deploy_ok("--all")
        self.assert_lines(result.output, f"Recovering committed run {self.HELD} (completing finalization)...", named)
        self.assertIn("  Recovery complete.", result.output)
        self.assertNotIn("changed after run", result.output)
        self.assertFalse(journal_file.exists())
        self.assertFalse(transient.exists())
        self.assertFalse((self.skills_dir / ".backups" / self.HELD / "alpha").exists())
        self.assertTrue((deletion / "SKILL.md").is_file())
        self.assert_no_spare_deletion_names()

    def listing_denied(self) -> tuple[mock._patch[mock.MagicMock | mock.AsyncMock], str]:
        """Refuse the listing of the skills root for alpha's spare deletion names, as a root the user cannot list
        refuses it, and return the warning that names it."""
        real_matching = file_presence.matching
        root = self.skills_dir

        def matching(folder: Path, pattern: str, **options: Any) -> list[Path]:
            if folder == root and pattern.startswith(deletion_name("alpha")):
                raise denied(folder)
            return real_matching(folder, pattern, **options)

        deletion = forward(self.skills_dir / deletion_name("alpha"))
        named = (
            f"  WARNING: Could not look for what is left of copies the deployer was deleting at {deletion}: Access is "
            f"denied. {SEE_RECOVERY_BACKUPS}"
        )
        return mock.patch.object(file_presence, "matching", side_effect=matching), named

    def test_a_root_whose_deletion_leftovers_cannot_be_listed_is_named_and_completes_a_committed_run(self) -> None:
        # The run is committed, so a root the deployer cannot list for leftovers fails no finalization: it is named,
        # and the copy the run does not keep is still deleted under its deletion name.
        journal_file = self.committed_fixture(retain=False)
        faulted, named = self.listing_denied()
        with faulted:
            result = self.deploy_ok("--all")
        self.assert_lines(result.output, f"Recovering committed run {self.HELD} (completing finalization)...", named)
        self.assertIn("  Recovery complete.", result.output)
        self.assertFalse(journal_file.exists())
        self.assertFalse((self.skills_dir / transient_name("alpha")).exists())
        self.assertFalse((self.skills_dir / deletion_name("alpha")).exists())

    def test_a_root_whose_deletion_leftovers_cannot_be_listed_is_named_and_fails_no_rollback(self) -> None:
        self.rolled_back_fixture()
        faulted, named = self.listing_denied()
        with faulted:
            result = self.deploy_ok("--all")
        self.assert_lines(result.output, f"Recovering uncommitted run {self.HELD} (rolling back)...", named)
        self.assertIn("  Recovery complete.", result.output)
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertFalse((self.skills_dir / transient_name("alpha")).exists())

    def test_a_spare_deletion_name_already_taken_is_drawn_again(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        deletion, _ = self.held_leftover()
        self.write(self.skills_dir / names.spare_deletion_name("alpha", "0123abcd") / "SKILL.md", "held too\n")
        with mock.patch("secrets.token_hex", side_effect=["0123abcd", "89abcdef"]) as drawn:
            spare = journal._free_deletion_name(DISK, deletion, "alpha")
        self.assertEqual(self.skills_dir / ".alpha.deploying-del.89abcdef", spare)
        self.assertEqual([mock.call(4), mock.call(4)], drawn.call_args_list)

    def test_only_the_deletion_name_is_looked_at_where_the_root_is_no_folder(self) -> None:
        self.write(self.root / "a-file", "not a folder\n")
        for root in (self.root / "a-file", self.root / "missing"):
            # A root that is no folder holds no spare deletion name, so nothing is named as a root it could not list.
            with self.subTest(root=root.name), mock.patch.object(DISK, "warn") as warned:
                self.assertEqual([], journal._deletion_leftovers(DISK, root / deletion_name("alpha")))
            warned.assert_not_called()

    def test_a_backup_directory_that_cannot_be_created_keeps_the_copy_and_finishes_a_committed_run(self) -> None:
        self.committed_fixture(retain=True)
        self.later_run()
        backups = self.skills_dir / ".backups" / self.HELD
        # The run is committed, so its items stay; the copy it replaced stays beside its item rather than holding
        # the journal and the lock until the folder can be made.
        with failing_at("make_directories", backups):
            result = self.deploy_fails("--all", pattern="transient backup already exists", changes_home=RECOVERS)
        self.assertIn(f"Backup path is not writable: {forward(backups.parent)}: Access is denied", result.output)
        self.assertIn("alpha's previous copy is kept at", result.output)
        self.assertFalse((self.home / ".claude" / "deployer" / "staging" / self.HELD / "journal.jsonl").exists())
        self.assertEqual("previous alpha\n", (self.skills_dir / "alpha.deploying-bak" / "SKILL.md").read_text("utf-8"))

    def test_an_unreadable_journal_fails_its_run_only(self) -> None:
        journal_file = self.rolled_back_fixture()
        self.later_run()
        with path_method_failing_at("read_text", journal_file):
            result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        self.assert_recovery_failed(result.output, journal_file)
        self.assertIn("installed by the interrupted run", self.skill_text("alpha"))

    def test_a_staging_directory_that_cannot_be_removed_is_left_named_and_the_next_deployment_deletes_it(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        journal_file = self.write_journal(self.HELD, install_entry("ghost", ZERO_HASH))
        self.later_run()
        run = self.staging_run(self.HELD)
        with failing_at("remove", run):
            result = self.deploy_ok("--all")
        self.assert_lines(
            result.output,
            f"  WARNING: Could not delete the staging folder {forward(run)}: Access is denied. It holds no journal, "
            "so the next deployment deletes it.",
            "  Recovery complete.",
            f"Recovering uncommitted run {self.NEXT} (rolling back)...",
        )
        self.assertFalse(journal_file.exists())
        self.assertTrue(run.is_dir())
        self.deploy_ok("--all")
        self.assertFalse(run.exists())

    def test_a_staging_folder_with_no_journal_that_cannot_be_removed_is_left_named_and_deleted_later(self) -> None:
        # A run stopped before it wrote its journal, or one whose journal is already gone, holds nothing to recover, so
        # a folder another program holds open is named rather than failing recovery.
        self.deployed(("alpha", "Alpha content"))
        run = self.staging_run(self.HELD)
        self.write(run / "skills" / "alpha" / "SKILL.md", "staged, never journaled\n")
        self.later_run()
        with failing_at("remove", run):
            result = self.deploy_ok("--all")
        self.assert_lines(
            result.output,
            f"  WARNING: Could not delete the staging folder {forward(run)}: Access is denied. It holds no journal, "
            "so the next deployment deletes it.",
            f"Recovering uncommitted run {self.NEXT} (rolling back)...",
        )
        self.assertNotIn("Recovery failed", result.output)
        self.assertTrue(run.is_dir())
        self.deploy_ok("--all")
        self.assertFalse(run.exists())

    def test_a_journal_that_cannot_be_removed_fails_its_run_only(self) -> None:
        # A journal left behind would be replayed after a later commit as a run that was never committed.
        self.deployed(("alpha", "Alpha content"))
        journal_file = self.write_journal(self.HELD, install_entry("ghost", ZERO_HASH))
        self.later_run()
        with failing_at("remove", journal_file):
            result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        self.assert_recovery_failed(result.output, journal_file)

    def assert_sent_to_the_manual_steps(self, output: str) -> None:
        """A committed run's completion stopped by a failure a rerun would meet again: the report gives the manual steps
        and promises no retry."""
        run = self.staging_run(self.HELD)
        self.assert_lines(
            output,
            f"Recovering committed run {self.HELD} (completing finalization)...",
            f"Recovering uncommitted run {self.NEXT} (rolling back)...",
        )
        self.assert_unreconciled(output, run / "journal.jsonl", committed=True)
        self.assert_recovery_stopped(output)
        self.assertNotIn(RECOVERY_STOPPED, output)
        self.assertNotIn("Unexpected", output)
        self.assertNotIn("Traceback", output)
        self.assertTrue((run / "journal.jsonl").is_file())
        self.assertFalse((self.home / ".claude" / "deployer" / "staging" / self.NEXT).exists())
        self.assertFalse(self.lock_dir.exists())

    @unittest.skipIf(sys.platform == "darwin", "APFS and HFS+ refuse a name that is not valid UTF-8")
    def test_an_installed_copy_holding_a_name_that_is_not_utf8_sends_a_committed_run_to_the_manual_steps(self) -> None:
        # The name tree_hash could not encode raised a UnicodeEncodeError no recovery handler caught, so the report
        # promised a retry that would meet the same name forever.
        self.committed_fixture(retain=False)
        self.later_run()
        unencodable = self.skills_dir / "alpha" / "note\udcff.md"
        unencodable.write_text("kept by the user\n", encoding="utf-8")
        result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        self.assert_sent_to_the_manual_steps(result.output)
        self.assert_lines(
            result.output,
            f"  ERROR: Cannot hash alpha: the name of {forward(self.skills_dir / 'alpha')}/note\\udcff.md is not valid "
            "UTF-8",
        )
        self.assertTrue(unencodable.is_file())
        self.assertTrue((self.skills_dir / "alpha.deploying-bak").is_dir())

    def test_each_failure_other_than_an_os_error_a_rerun_repeats_sends_a_committed_run_to_the_manual_steps(
        self,
    ) -> None:
        # The catalogue is journal.RECOVERY_FAILURES past OSError: a refusal of what stands on disk, and a name or text
        # the deployer cannot encode or decode. Each is injected into both steps of a committed run's completion: the
        # check of what it installed, and the settling of the copy it replaced. Each report is pinned whole, against
        # literals: _guarded's line naming the run, the path, and the reason, with a refusal's step below it. A refusal
        # from hashing is read by _hash_existing, which prints it and reads the item as changed, so it never reaches
        # _guarded and is pinned as that report.
        failures: list[tuple[Exception, str | None]] = [
            (DeployError("ERROR: synthetic refusal", "Synthetic remedy."), None),
            (
                UnicodeEncodeError("utf-8", "note\udcff.md", 4, 5, "surrogates not allowed"),
                "UnicodeEncodeError: 'utf-8' codec can't encode character '\\udcff' in position 4: surrogates not "
                "allowed",
            ),
            (
                UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
                "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte",
            ),
        ]
        # The table covers every class the catalogue names but OSError, which the suites above inject.
        for expected in journal.RECOVERY_FAILURES:
            if expected is not OSError:
                self.assertTrue(any(isinstance(error, expected) for error, _ in failures), expected)
        # The copy is settled by renaming it to its deletion name, the first change its deletion makes.
        steps = (("hash_path", "alpha", "deployer.hashing"), ("move", "alpha.deploying-bak", "deployer.fsops"))
        for error, reason in failures:
            for function, item, module in steps:
                with self.subTest(error=type(error).__name__, step=function):
                    self.start(Path(self.enterContext(tempfile.TemporaryDirectory(prefix="deploy-test."))))
                    self.committed_fixture(retain=False)
                    self.later_run()
                    path = self.skills_dir / item
                    installed = hashing.hash_path(self.skills_dir / "alpha")
                    with failing_at(function, path, module, error):
                        result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
                    self.assert_sent_to_the_manual_steps(result.output)
                    failed_at = f"  ERROR: Recovery of run {self.HELD} failed at {forward(path)}: "
                    if reason is not None:
                        expected_lines = [f"{failed_at}{reason}"]
                    elif function == "hash_path":
                        expected_lines = [
                            "  ERROR: synthetic refusal",
                            "  Synthetic remedy.",
                            f"  WARNING: Installed alpha hash mismatch (expected {installed}, got unsafe)",
                        ]
                    else:
                        expected_lines = [f"{failed_at}synthetic refusal", "  Synthetic remedy."]
                    printed = result.output.splitlines()
                    self.assertIn(expected_lines[0], printed, result.output)
                    at = printed.index(expected_lines[0])
                    self.assertEqual(expected_lines, printed[at : at + len(expected_lines)], result.output)
                    self.assertTrue((self.skills_dir / "alpha.deploying-bak").is_dir())

    def test_an_os_error_naming_no_path_or_reason_is_named_at_its_step_by_its_message(self) -> None:
        # An OSError raised with a message alone has no filename and no strerror: the report names the step's path
        # and the message, pinned against a literal.
        self.committed_fixture(retain=False)
        alpha = self.skills_dir / "alpha"
        with failing_at("hash_path", alpha, "deployer.hashing", OSError("synthetic plain failure")):
            result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        self.assert_lines(
            result.output, f"  ERROR: Recovery of run {self.HELD} failed at {forward(alpha)}: synthetic plain failure"
        )

    def test_an_os_error_naming_no_path_or_reason_is_named_at_its_rollback_step_by_its_message(self) -> None:
        # The rollback's twin of the test above: its steps are named by the item each undoes.
        self.rolled_back_fixture()
        alpha = self.skills_dir / "alpha"
        with failing_at("hash_path", alpha, "deployer.hashing", OSError("synthetic plain failure")):
            result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        self.assert_lines(
            result.output, f"  ERROR: Recovery of run {self.HELD} failed at {forward(alpha)}: synthetic plain failure"
        )

    def test_each_failure_recovery_expects_outside_a_step_fails_its_run_and_the_next_still_recovers(self) -> None:
        # The catalogue is journal.RECOVERY_FAILURES, each raised from _recover_run itself, outside any step _guarded
        # runs: reading the run's journal. recover_incomplete reports it at the run's staging folder with the manual
        # steps, keeps the run, and goes on to the next run, so no class of it stops recovery as an unexpected error
        # would. Each report is pinned whole, against literals, for a run committed and one not.
        failures: list[tuple[Exception, tuple[str, ...]]] = [
            (OSError("synthetic plain failure"), ("synthetic plain failure",)),
            (
                DeployError("ERROR: synthetic refusal", "Synthetic remedy."),
                ("synthetic refusal", "  Synthetic remedy."),
            ),
            (
                UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
                ("UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte",),
            ),
        ]
        for expected in journal.RECOVERY_FAILURES:
            self.assertTrue(any(isinstance(error, expected) for error, _ in failures), expected)
        real_read = journal._read_entries
        for error, (reason, *more) in failures:
            for committed in (False, True):
                with self.subTest(error=type(error).__name__, committed=committed):
                    self.start(Path(self.enterContext(tempfile.TemporaryDirectory(prefix="deploy-test."))))
                    journal_file = self.committed_fixture(retain=False) if committed else self.rolled_back_fixture()
                    self.later_run()
                    installed = hashing.hash_path(self.skills_dir / "alpha")

                    def read(path: Path, run_id: str, failure: Exception = error) -> journal.Entries:
                        if run_id == self.HELD:
                            raise failure
                        return real_read(path, run_id)

                    with mock.patch.object(journal, "_read_entries", side_effect=read):
                        result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
                    run = self.staging_run(self.HELD)
                    keep = "keep the copies it installed" if committed else "put back the copies it replaced"
                    report = [
                        f"  ERROR: Recovery of run {self.HELD} failed at {forward(run)}: {reason}",
                        *more,
                        f"  Run {self.HELD} was {'' if committed else 'not '}committed to the manifest, so {keep}. "
                        "A replaced copy sits beside its item as <name>.deploying-bak; a retained backup is under "
                        f".backups/{self.HELD}/ in the same root. {CHECKING_STEP}",
                        f"  When no .deploying-bak or .deploying-chk remains, delete {forward(run)} and rerun with "
                        "--dry-run. "
                        f"{SEE_RECOVERY_FAILED}",
                    ]
                    printed = result.stderr.splitlines()
                    self.assertIn(report[0], printed, result.output)
                    at = printed.index(report[0])
                    self.assertEqual(report, printed[at : at + len(report)], result.output)
                    self.assert_lines(
                        result.output,
                        f"Recovering uncommitted run {self.NEXT} (rolling back)...",
                        "ERROR: Recovery failed, so this deployment stopped before deploying anything.",
                    )
                    self.assertNotIn(RECOVERY_STOPPED, result.output)
                    self.assertNotIn("Traceback", result.output)
                    self.assertTrue(journal_file.is_file())
                    self.assertFalse((run.parent / self.NEXT).exists())
                    self.assertEqual(installed, hashing.hash_path(self.skills_dir / "alpha"))
                    self.assertFalse(self.lock_dir.exists())

    def test_an_unlistable_staging_root_fails_recovery_and_releases_the_lock(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        staging = self.home / ".claude" / "deployer" / "staging"
        with path_method_failing_at("iterdir", staging):
            result = self.deploy_fails("--all", pattern="Recovery failed")
        self.assert_refusal(
            result.output,
            f"  ERROR: Cannot list the staging runs in {forward(staging)}: Access is denied",
            f"  {SEE_RECOVERY_FAILED}",
        )
        self.assert_lines(
            result.output,
            "ERROR: Recovery failed, so this deployment stopped before deploying anything.",
        )
        self.assertNotIn("Traceback", result.output)
        self.assertFalse(self.lock_dir.exists())

    def test_journaled_runs_says_which_remaining_run_the_manifest_records_as_committed(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        self.assertEqual([], journal.journaled_runs(self.paths))
        self.write_journal("20260101-000000-done", install_entry("alpha", ZERO_HASH))
        self.write_journal("20260101-000000-kill", install_entry("alpha", ZERO_HASH))
        self.staging_run("20260101-000000-none")
        self.commit("20260101-000000-done")
        self.assertEqual(
            [("20260101-000000-done", True), ("20260101-000000-kill", False)], journal.journaled_runs(self.paths)
        )
        self.write(self.manifest_file, "not a manifest\n")
        self.assertIsNone(journal.journaled_runs(self.paths))

    def interrupted_startup_run(self, committed: bool) -> Path:
        """Deploy alpha, then leave the journal of a run killed after it replaced alpha, committed or not."""
        self.deployed(("alpha", "Alpha content"))
        original = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / "alpha.deploying-bak")
        self.write(self.skills_dir / "alpha" / "SKILL.md", "installed by the interrupted run\n")
        installed = hashing.hash_path(self.skills_dir / "alpha")
        journal_file = self.write_journal(
            "20260101-000000-kill", backup_entry("alpha", original), install_entry("alpha", installed)
        )
        if committed:
            data = self.manifest()
            for entry in data["sources"].values():
                entry["skills"]["alpha"]["hash"] = installed
            data["last_run_id"] = "20260101-000000-kill"
            self.write_manifest(data)
        return journal_file

    def assert_startup_recovery_stops(self, committed: bool, state: str) -> None:
        journal_file = self.interrupted_startup_run(committed)
        # Rolling back moves the backup into place; completing a committed run renames it to its deletion name first.
        real = fsops.move

        def failing(source: Path, *rest: Path) -> None:
            if source.name == "alpha.deploying-bak":
                raise RuntimeError("synthetic recovery failure")
            real(source, *rest)

        with mock.patch("deployer.fsops.move", side_effect=failing):
            result = self.deploy_fails("--all", pattern="Unexpected RuntimeError", changes_home=RECOVERS)
        self.assertEqual(1, result.code)
        heading = (
            "committed run 20260101-000000-kill (completing finalization)"
            if committed
            else "uncommitted run 20260101-000000-kill (rolling back)"
        )
        self.assert_lines(result.output, f"Recovering {heading}...")
        self.assertTrue(
            result.output.endswith(
                "\nERROR: Unexpected RuntimeError: synthetic recovery failure\n"
                f"{RECOVERY_STOPPED}\n"
                f"{state}\n"
                f"{SEE_RECOVERY_FAILED}\n\n"
            ),
            result.output,
        )
        self.assertNotIn("nothing was deployed", result.output)
        self.assertNotIn("Traceback", result.output)
        self.assertFalse(self.lock_dir.exists())
        self.assertTrue(journal_file.is_file())
        self.assertEqual(committed, self.manifest()["last_run_id"] == "20260101-000000-kill")
        result = self.deploy_ok("--all")
        self.assertIn(f"Recovering {heading}...", result.output)
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertFalse(journal_file.parent.exists())
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())

    def test_an_unexpected_error_in_startup_recovery_of_an_uncommitted_run_says_it_is_rolled_back(self) -> None:
        self.assert_startup_recovery_stops(
            False,
            RUN_NOT_COMMITTED.format(run_id="20260101-000000-kill"),
        )

    def test_an_unexpected_error_in_startup_recovery_of_a_committed_run_says_its_changes_are_installed(self) -> None:
        self.assert_startup_recovery_stops(
            True,
            RUN_COMMITTED.format(run_id="20260101-000000-kill"),
        )

    def test_an_os_error_while_reconciling_a_failed_deployment_keeps_the_original_error(self) -> None:
        self.deployed(("alpha", "Original alpha"), ("obsolete", "Original obsolete"))
        self.remove_skill("obsolete")
        self.make_skill("alpha", "Updated alpha")
        real_move = fsops.move

        def failing_move(source: Path, destination: Path) -> None:
            if "staging" in source.parts and source.name == "alpha" and destination == self.skills_dir / "alpha":
                raise OSError("synthetic install move failure")
            real_move(source, destination)

        transient = self.skills_dir / "obsolete.deploying-bak"
        with (
            mock.patch("deployer.fsops.move", side_effect=failing_move),
            failing_at("hash_path", transient, "deployer.hashing"),
        ):
            result = self.deploy_fails("--all", pattern="Immediate recovery failed", changes_home=FAILS_PARTWAY)
        self.assertIn("synthetic install move failure", result.output)
        self.assertRegex(result.output, rf"  ERROR: Recovery of run \S+ failed at {re.escape(forward(transient))}: ")
        self.assertNotIn("Traceback", result.output)
        self.assertTrue((transient / "SKILL.md").is_file())
        result = self.deploy_ok("--all", probe=lambda pid: platform_support.ProcessStatus(False, None))
        self.assertIn("Recovery complete.", result.output)
        self.assertIn("obsolete", self.report_groups(result.output, "DEPLOYED")["REMOVED"][0])
        self.assertFalse(transient.exists())
        self.assertIn("Updated alpha", self.skill_text("alpha"))


class ImmediateRecoveryExceptionTests(RecoveryTestCase):
    """Real CLI exit statuses after a deployment failure and a second failure while replaying its journal."""

    def assert_stopped_report(self, stderr: str, run_id: str, recovery_failure: str, committed: bool) -> None:
        """The report ends saying how recovery stopped and whether the run was committed to the manifest."""
        state = (
            f"Run {run_id} was committed to the manifest, so its changes are installed and the manifest holds "
            "them; the next deployment finishes its cleanup."
            if committed
            else f"Run {run_id} was not committed to the manifest, so the manifest does not hold its changes; "
            "the next deployment rolls them back."
        )
        if recovery_failure == "KeyboardInterrupt":
            stopped = "Cancelled during recovery; the next deployment finishes recovering before it deploys.\n"
            see = ""
        else:
            stopped = f"ERROR: Unexpected RuntimeError: synthetic immediate recovery failure\n{RECOVERY_STOPPED}\n"
            see = f"{SEE_RECOVERY_FAILED}\n"
        self.assertTrue(stderr.endswith(f"\n{stopped}{state}\n{see}\n"), stderr)

    def assert_stopped_recovery(
        self, recovery_failure: str, *, deployment_failure: str = "OSError", committed: bool = False
    ) -> None:
        self.deployed(("alpha", "Original alpha"), ("beta", "Original beta"))
        original_manifest = self.manifest_file.read_bytes()
        if committed:
            self.write(self.skills_dir / "alpha" / "SKILL.md", "precious local alpha\n")
        original_alpha = hashing.hash_path(self.skills_dir / "alpha")
        original_beta = hashing.hash_path(self.skills_dir / "beta")
        self.make_skill("alpha", "Updated alpha")
        self.make_skill("beta", "Updated beta")
        source_before = tree_state(self.source)
        home_before = tree_state(self.home)
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                """
import io
import os
import sys
from pathlib import Path
from unittest import mock
from deployer import cli, errors, fsops
from deployer.paths import Paths

source, home = Path(sys.argv[1]), Path(sys.argv[2])
committed = sys.argv[3] == "committed"
deployment_error = {"OSError": OSError, "KeyboardInterrupt": KeyboardInterrupt}[sys.argv[4]]
recovery_error = {"RuntimeError": RuntimeError, "KeyboardInterrupt": KeyboardInterrupt}[sys.argv[5]]
real_move = fsops.move
failed = False

def failing_move(source, destination):
    global failed
    installing = "staging" in source.parts and destination == home / ".claude" / "skills" / "beta"
    preserving = ".backups" in destination.parts
    if not failed and (preserving if committed else installing):
        failed = True
        raise deployment_error("synthetic deployment failure")
    if failed and source.name == "alpha.deploying-bak":
        raise recovery_error("synthetic immediate recovery failure")
    real_move(source, destination)

os.environ[errors.DEBUG_VARIABLE] = ""
arguments = ["--all", "--force-item", "alpha"] if committed else ["--all"]
with mock.patch("deployer.fsops.move", side_effect=failing_move):
    raise SystemExit(cli.main(arguments, Paths(source, home), io.StringIO()))
""",
                str(self.source),
                str(self.home),
                "committed" if committed else "uncommitted",
                deployment_failure,
                recovery_failure,
            ],
            cwd=REPOSITORY_ROOT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assert_run_unchanged(
            Result(result.returncode, result.stdout + result.stderr),
            self.source,
            source_before,
            self.home,
            home_before,
            changes_home=FAILS_PARTWAY,
        )
        self.assertEqual(130 if recovery_failure == "KeyboardInterrupt" else 1, result.returncode, result.stderr)
        # A failed file operation is named as every command names one, and Ctrl+C as a cancellation.
        opening = {
            "OSError": [
                "ERROR: Could not finish the deployment: synthetic deployment failure",
                "Check that the path exists and that you can read it, then retry.",
                "Rerun with --debug to see the traceback.",
                "",
                "Deployment failed; reconciling the current journal before exit...",
            ],
            "KeyboardInterrupt": [
                "Cancelled after the deployment began; its changes are reconciled before exit.",
                "",
                "Deployment cancelled; reconciling the current journal before exit...",
            ],
        }[deployment_failure]
        self.assert_refusal(result.stderr, *opening)
        self.assertNotIn(f"Unexpected {deployment_failure}", result.stderr)
        runs = list(self.paths.staging_root.iterdir())
        self.assertEqual(1, len(runs))
        self.assert_stopped_report(result.stderr, runs[0].name, recovery_failure, committed)
        self.assertNotIn("nothing was deployed", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("DEPLOYED", result.stdout)
        self.assertFalse(self.lock_dir.exists())
        journal_file = runs[0] / "journal.jsonl"
        self.assertTrue(journal_file.is_file())
        self.assertEqual(original_alpha, hashing.hash_path(self.skills_dir / "alpha.deploying-bak"))
        if committed:
            self.assertEqual(runs[0].name, self.manifest()["last_run_id"])
            self.assertIn("Updated alpha", self.skill_text("alpha"))
        else:
            self.assertEqual(original_manifest, self.manifest_file.read_bytes())
            self.assertFalse((self.skills_dir / "alpha").exists())
            self.assertEqual(original_beta, hashing.hash_path(self.skills_dir / "beta"))
            self.assertFalse((self.skills_dir / "beta.deploying-bak").exists())
        retry = self.deploy_ok("--all")
        self.assertIn(f"Recovering {'committed' if committed else 'uncommitted'} run {runs[0].name}", retry.output)
        self.assertNotIn("Stale lock", retry.output)
        self.assertFalse(runs[0].exists())
        self.assertFalse(self.lock_dir.exists())
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertIn("Updated alpha", self.skill_text("alpha"))
        self.assertIn("Updated beta", self.skill_text("beta"))
        if committed:
            backup = self.skills_dir / ".backups" / runs[0].name / "alpha"
            self.assertEqual(original_alpha, hashing.hash_path(backup))
            self.assertEqual("precious local alpha\n", (backup / "SKILL.md").read_text(encoding="utf-8"))

    def test_ctrl_c_during_immediate_rollback_exits_130_and_the_next_deployment_recovers(self) -> None:
        self.assert_stopped_recovery("KeyboardInterrupt")

    def test_a_second_ctrl_c_during_immediate_rollback_exits_130_and_releases_the_lock(self) -> None:
        self.assert_stopped_recovery("KeyboardInterrupt", deployment_failure="KeyboardInterrupt")

    def test_an_unexpected_immediate_rollback_error_is_reported_and_releases_the_lock(self) -> None:
        self.assert_stopped_recovery("RuntimeError")

    # After the commit a failed move into .backups keeps the copy beside its item and the run finishes, so the
    # committed cases stop the run there with Ctrl+C, which nothing after the commit absorbs.
    def test_ctrl_c_during_immediate_committed_recovery_preserves_the_backup_and_releases_the_lock(self) -> None:
        self.assert_stopped_recovery("KeyboardInterrupt", deployment_failure="KeyboardInterrupt", committed=True)

    def test_an_unexpected_immediate_committed_recovery_error_preserves_the_backup_and_releases_the_lock(self) -> None:
        self.assert_stopped_recovery("RuntimeError", deployment_failure="KeyboardInterrupt", committed=True)


class RecoveryBranchTests(RecoveryTestCase):
    """Each way recovery completes or stops, with the exact lines it prints and the tree it leaves."""

    RUN = "20260101-000000-done"

    def committed_with_kept_backup(self) -> tuple[Path, Path]:
        """A committed --force-item run interrupted before it moved the copy it kept to .backups/."""
        self.deployed(("alpha", "Alpha content"))
        self.write(self.skills_dir / "alpha.deploying-bak" / "SKILL.md", "previous alpha\n")
        backup_hash = hashing.hash_path(self.skills_dir / "alpha.deploying-bak")
        self.commit(self.RUN)
        journal_file = self.write_journal(
            self.RUN,
            backup_entry("alpha", backup_hash, retain=True, run_id=self.RUN),
            install_entry("alpha", hashing.hash_path(self.skills_dir / "alpha")),
        )
        return journal_file, self.skills_dir / ".backups" / self.RUN / "alpha"

    def assert_completion_stopped(self, journal_file: Path, warning: str, changes_home: str = "") -> None:
        result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=changes_home)
        self.assert_lines(result.output, f"Recovering committed run {self.RUN} (completing finalization)...", warning)
        self.assert_unreconciled(result.output, journal_file, committed=True)
        self.assert_recovery_stopped(result.output)
        self.assertNotIn("Preserved backup", result.output)
        self.assertTrue(journal_file.is_file())
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertFalse(self.lock_dir.exists())

    def test_a_run_killed_after_its_commit_is_completed_and_its_kept_backup_preserved(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        self.write(self.skills_dir / "alpha" / "SKILL.md", "edited by hand\n")
        self.make_skill("alpha", "Updated alpha")
        with mock.patch("deployer.pipeline._finalize", side_effect=SystemExit(1)), self.assertRaises(SystemExit):
            self.deploy("--all", "--force-item", "alpha", changes_home=FAILS_PARTWAY)
        run_id = self.manifest()["last_run_id"]
        self.assertTrue((self.skills_dir / "alpha.deploying-bak").is_dir())
        result = self.deploy_ok("--all", probe=lambda pid: platform_support.ProcessStatus(False, None))
        self.assert_lines(
            result.output,
            f"Recovering committed run {run_id} (completing finalization)...",
            f"  Preserved backup: alpha -> .backups/{run_id}/alpha",
            "  Recovery complete.",
        )
        self.assertEqual(
            "edited by hand\n",
            (self.skills_dir / ".backups" / run_id / "alpha" / "SKILL.md").read_text(encoding="utf-8"),
        )
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertIn("Updated alpha", self.skill_text("alpha"))
        self.assertFalse((self.home / ".claude" / "deployer" / "staging" / run_id).exists())

    def test_a_kept_backup_already_preserved_completes_the_run(self) -> None:
        _, destination = self.committed_with_kept_backup()
        destination.parent.mkdir(parents=True)
        (self.skills_dir / "alpha.deploying-bak").rename(destination)
        result = self.deploy_ok("--all")
        self.assert_lines(result.output, f"Recovering committed run {self.RUN} (completing finalization)...")
        self.assertNotIn("Preserved backup", result.output)
        # A copy an earlier attempt already moved is not moved again, so nothing warns that it stayed behind.
        self.assertNotIn("WARNING", result.output)
        self.assertEqual("previous alpha\n", (destination / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_transient_and_a_permanent_backup_both_there_keep_the_transient_and_complete(self) -> None:
        journal_file, destination = self.committed_with_kept_backup()
        self.write(destination / "SKILL.md", "previous alpha\n")
        result = self.deploy_fails("--all", pattern="transient backup already exists", changes_home=RECOVERS)
        self.assertIn(f"Something is already at {forward(destination)}", result.output)
        self.assertIn("  Recovery complete.", result.output.splitlines())
        self.assertFalse(journal_file.exists())
        self.assertTrue((self.skills_dir / "alpha.deploying-bak" / "SKILL.md").is_file())
        self.assertTrue((destination / "SKILL.md").is_file())

    def test_a_missing_backup_stops_completion(self) -> None:
        journal_file, destination = self.committed_with_kept_backup()
        shutil.rmtree(self.skills_dir / "alpha.deploying-bak")
        self.assert_completion_stopped(journal_file, "  WARNING: Cannot find backup for alpha", RECOVERS)
        self.assertFalse(destination.exists())

    def test_a_changed_kept_backup_is_preserved_whatever_its_content_as_the_run_itself_keeps_it(self) -> None:
        journal_file, destination = self.committed_with_kept_backup()
        self.write(self.skills_dir / "alpha.deploying-bak" / "SKILL.md", "changed after the run\n")
        result = self.deploy_ok("--all")
        self.assert_lines(
            result.output,
            f"Recovering committed run {self.RUN} (completing finalization)...",
            f"  Preserved backup: alpha -> .backups/{self.RUN}/alpha",
            "  Recovery complete.",
        )
        self.assertNotIn("WARNING", result.output)
        self.assertFalse(journal_file.exists())
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertEqual("changed after the run\n", (destination / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_changed_permanent_backup_completes_as_a_kept_copy_is_kept_whatever_its_content(self) -> None:
        journal_file, destination = self.committed_with_kept_backup()
        destination.parent.mkdir(parents=True)
        (self.skills_dir / "alpha.deploying-bak").rename(destination)
        self.write(destination / "SKILL.md", "changed after the run\n")
        result = self.deploy_ok("--all")
        self.assert_lines(result.output, "  Recovery complete.")
        self.assertNotIn("WARNING", result.output)
        self.assertFalse(journal_file.exists())
        self.assertEqual("changed after the run\n", (destination / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_retry_after_a_changed_kept_backup_was_moved_completes(self) -> None:
        # The first attempt moves the changed copy, then stops before it clears the journal; the retry meets the copy
        # already under .backups and finishes as the first attempt would have.
        journal_file, destination = self.committed_with_kept_backup()
        self.write(self.skills_dir / "alpha.deploying-bak" / "SKILL.md", "changed after the run\n")
        with failing_at("remove", journal_file):
            first = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        self.assert_lines(first.output, f"  Preserved backup: alpha -> .backups/{self.RUN}/alpha")
        self.assertTrue(journal_file.is_file())
        retried = self.deploy_ok("--all")
        self.assert_lines(retried.output, "  Recovery complete.")
        self.assertNotIn("WARNING", retried.output)
        self.assertFalse(journal_file.exists())
        self.assertEqual("changed after the run\n", (destination / "SKILL.md").read_text(encoding="utf-8"))

    def test_an_installed_copy_changed_after_a_committed_run_stops_completion_and_keeps_both_copies(self) -> None:
        journal_file, destination = self.committed_with_kept_backup()
        installed = hashing.hash_path(self.skills_dir / "alpha")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "edited after the run\n")
        edited = hashing.hash_path(self.skills_dir / "alpha")
        self.assertNotEqual(installed, edited)
        self.assert_completion_stopped(
            journal_file, f"  WARNING: Installed alpha hash mismatch (expected {installed}, got {edited})"
        )
        self.assertIn("edited after the run", self.skill_text("alpha"))
        self.assertEqual(
            "previous alpha\n", (self.skills_dir / "alpha.deploying-bak" / "SKILL.md").read_text(encoding="utf-8")
        )
        self.assertFalse(destination.exists())

    def test_an_installed_copy_holding_a_link_never_matches_and_stops_completion(self) -> None:
        journal_file, destination = self.committed_with_kept_backup()
        installed = hashing.hash_path(self.skills_dir / "alpha")
        outside = self.root / "outside-alpha"
        outside.mkdir()
        link = self.skills_dir / "alpha" / "linked"
        make_directory_link(link, outside)
        result = self.deploy_fails("--all", pattern="Recovery failed")
        self.assert_refusal(
            result.output,
            f"  ERROR: Refusing to hash content containing a symlink or junction: {forward(link)}",
            # Pinned against a literal: the step a user reads.
            "  Remove the link, or replace it with a copy of what it points to, then rerun with --dry-run.",
        )
        self.assert_lines(
            result.output,
            f"Recovering committed run {self.RUN} (completing finalization)...",
            f"  WARNING: Installed alpha hash mismatch (expected {installed}, got unsafe)",
        )
        self.assert_unreconciled(result.output, journal_file, committed=True)
        self.assert_recovery_stopped(result.output)
        self.assertTrue(journal_file.is_file())
        self.assertFalse(destination.exists())

    def test_a_staging_run_that_is_a_link_is_not_replayed(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        outside = self.root / "outside-run"
        self.write(outside / "journal.jsonl", journal_line(install_entry("alpha", ZERO_HASH)))
        staging = self.home / ".claude" / "deployer" / "staging"
        staging.mkdir(parents=True, exist_ok=True)
        link = staging / self.RUN
        make_directory_link(link, outside)
        result = self.deploy_fails("--all", pattern="was not replayed")
        # On stderr, both of them, where every refusal and its step go.
        self.assert_refusal(
            result.stderr,
            f"  ERROR: Staging run is a symlink or junction and was not replayed: {forward(link)}",
            LINKED_RUN_STEP,
        )
        self.assert_recovery_stopped(result.output)
        self.assertNotIn(f"Recovering committed run {self.RUN}", result.output)
        self.assertNotIn(f"Recovering uncommitted run {self.RUN}", result.output)
        self.assertIn("Alpha content", self.skill_text("alpha"))

    def uncommitted_replacement(self) -> Path:
        """An uncommitted run that moved alpha aside and installed a new copy, then stopped before its commit."""
        self.deployed(("alpha", "Alpha content"))
        original = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / "alpha.deploying-bak")
        self.write(self.skills_dir / "alpha" / "SKILL.md", "installed by the interrupted run\n")
        installed = hashing.hash_path(self.skills_dir / "alpha")
        return self.write_journal(self.RUN, backup_entry("alpha", original), install_entry("alpha", installed))

    def assert_rollback_stopped(self, journal_file: Path, *warnings: str, changes_home: str = "") -> None:
        result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=changes_home)
        self.assert_lines(result.output, f"Recovering uncommitted run {self.RUN} (rolling back)...", *warnings)
        self.assert_unreconciled(result.output, journal_file, committed=False)
        self.assert_recovery_stopped(result.output)
        self.assertNotIn("Recovery complete", result.output)
        self.assertTrue(journal_file.is_file())
        self.assertFalse(self.lock_dir.exists())

    def test_an_installed_copy_changed_after_an_uncommitted_run_is_not_rolled_back(self) -> None:
        journal_file = self.uncommitted_replacement()
        self.append(self.skills_dir / "alpha" / "SKILL.md", "edited after the run\n")
        self.assert_rollback_stopped(
            journal_file,
            "  WARNING: Cannot rollback install of alpha (hash mismatch)",
            "  WARNING: Both alpha and alpha.deploying-bak exist during rollback",
        )
        self.assertEqual(
            "installed by the interrupted run\nedited after the run\n",
            (self.skills_dir / "alpha" / "SKILL.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "Alpha content", (self.skills_dir / "alpha.deploying-bak" / "SKILL.md").read_text(encoding="utf-8")
        )

    def assert_kept_holding_left_out(self, planted: str, plant: Callable[[Path], object]) -> None:
        """A rollback keeps the copy the run installed, which still matches the hash the run recorded for it, once
        plant put in it what that hash leaves out: it stops for alpha, naming planted, and leaves both copies."""
        journal_file = self.uncommitted_replacement()
        alpha = self.skills_dir / "alpha"
        plant(alpha)
        self.assertTrue(hashing.left_out(alpha), "the hash must leave out what was planted for the test to hold")
        self.assert_rollback_stopped(
            journal_file,
            HOLDS_LEFT_OUT.format(planted),
            "  WARNING: Both alpha and alpha.deploying-bak exist during rollback",
        )
        self.assertEqual("installed by the interrupted run\n", (alpha / "SKILL.md").read_text(encoding="utf-8"))
        self.assertIn(
            "Alpha content", (self.skills_dir / "alpha.deploying-bak" / "SKILL.md").read_text(encoding="utf-8")
        )
        self.assertFalse((self.skills_dir / deletion_name("alpha")).exists())

    def test_an_installed_copy_holding_a_pyc_its_hash_leaves_out_is_kept_and_stops_rollback(self) -> None:
        def plant(alpha: Path) -> None:
            (alpha / "local.pyc").write_bytes(b"\x00user bytecode")

        self.assert_kept_holding_left_out("local.pyc", plant)
        self.assertEqual(b"\x00user bytecode", (self.skills_dir / "alpha" / "local.pyc").read_bytes())

    def test_an_installed_copy_holding_a_bytecode_cache_its_hash_leaves_out_is_kept_and_stops_rollback(self) -> None:
        def plant(alpha: Path) -> None:
            (alpha / "__pycache__").mkdir()
            (alpha / "__pycache__" / "x.pyc").write_bytes(b"\x00cache")

        self.assert_kept_holding_left_out("__pycache__", plant)
        self.assertEqual(b"\x00cache", (self.skills_dir / "alpha" / "__pycache__" / "x.pyc").read_bytes())

    def test_an_installed_copy_holding_a_sidecar_its_hash_leaves_out_is_kept_and_stops_rollback(self) -> None:
        def plant(alpha: Path) -> None:
            (alpha / "._SKILL.md").write_bytes(SIDECAR_BYTES)

        self.assert_kept_holding_left_out("._SKILL.md", plant)
        self.assertEqual(SIDECAR_BYTES, (self.skills_dir / "alpha" / "._SKILL.md").read_bytes())

    def test_a_failed_runs_own_rollback_keeps_an_installed_copy_holding_what_its_hash_leaves_out(self) -> None:
        # The run fails at its commit, after its install, and its own rollback, in the same process, meets the copy.
        self.deployed(("alpha", "Original alpha"))
        self.make_skill("alpha", "Updated alpha")
        alpha = self.skills_dir / "alpha"
        real_write = fsops.write_atomic

        def failing_commit(path: Path, content: bytes) -> None:
            if path == self.manifest_file:
                (alpha / "local.pyc").write_bytes(b"\x00user bytecode")
                raise denied(path)
            real_write(path, content)

        with mock.patch("deployer.fsops.write_atomic", side_effect=failing_commit):
            result = self.deploy_fails("--all", pattern="Cannot rollback install", changes_home=FAILS_PARTWAY)
        self.assert_lines(result.output, HOLDS_LEFT_OUT.format("local.pyc"))
        self.assertEqual(b"\x00user bytecode", (alpha / "local.pyc").read_bytes())
        self.assertIn("Updated alpha", self.skill_text("alpha"))
        self.assertIn(
            "Original alpha", (self.skills_dir / "alpha.deploying-bak" / "SKILL.md").read_text(encoding="utf-8")
        )

    def test_a_new_items_installed_copy_holding_what_its_hash_leaves_out_stops_rollback_alone(self) -> None:
        # No replaced copy stands behind a new item, so its own step is the only one that can stop the rollback: kept
        # and reported as reconciled, the run's copy would stay in the root with no journal and no manifest entry.
        self.deployed(("alpha", "Alpha content"))
        beta = self.skills_dir / "beta"
        self.write(beta / "SKILL.md", "installed by the interrupted run\n")
        journal_file = self.write_journal(self.RUN, install_entry("beta", hashing.hash_path(beta)))
        (beta / "local.pyc").write_bytes(b"\x00user bytecode")
        self.assert_rollback_stopped(journal_file, HOLDS_LEFT_OUT.replace("alpha", "beta").format("local.pyc"))
        self.assertEqual(b"\x00user bytecode", (beta / "local.pyc").read_bytes())
        self.assertEqual("installed by the interrupted run\n", (beta / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_kept_installed_copy_is_rolled_back_once_what_its_hash_leaves_out_is_gone(self) -> None:
        # The stop is no dead end: the warning names everything the copy holds that the hash leaves out, sorted as
        # left_out gives it, so once the user removes what it names, the next deployment's recovery rolls the run back.
        alpha = self.skills_dir / "alpha"

        def plant(alpha: Path) -> None:
            (alpha / "local.pyc").write_bytes(b"\x00user bytecode")
            (alpha / "__pycache__").mkdir()
            (alpha / "__pycache__" / "x.pyc").write_bytes(b"\x00cache")
            (alpha / "._SKILL.md").write_bytes(SIDECAR_BYTES)

        self.assert_kept_holding_left_out("._SKILL.md, __pycache__, local.pyc", plant)
        for named in ("._SKILL.md", "__pycache__", "local.pyc"):
            fsops.remove(alpha / named)
        result = self.deploy_ok("--all")
        self.assert_lines(result.output, f"Recovering uncommitted run {self.RUN} (rolling back)...")
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())

    def test_an_installed_copy_whose_left_out_files_cannot_be_read_is_kept_and_stops_rollback(self) -> None:
        # A failed look at what the hash leaves out fails the step, closed: the copy is never deleted unread.
        journal_file = self.uncommitted_replacement()
        alpha = self.skills_dir / "alpha"
        with failing_at("left_out", alpha, "deployer.hashing"):
            self.assert_rollback_stopped(
                journal_file,
                f"  ERROR: Recovery of run {self.RUN} failed at {forward(alpha)}: Access is denied",
                "  WARNING: Both alpha and alpha.deploying-bak exist during rollback",
            )
        self.assertEqual("installed by the interrupted run\n", (alpha / "SKILL.md").read_text(encoding="utf-8"))

    def test_an_installed_copy_that_appears_while_rollback_reads_it_is_not_removed(self) -> None:
        journal_file = self.uncommitted_replacement()
        alpha = self.skills_dir / "alpha"
        read = journal._hash_existing

        def appearing(recovery: RecoveryIO, path: Path, journaled: str) -> str | None:
            # Absent when hashed, present when checked: something wrote it between the two reads.
            return None if path == alpha else read(recovery, path, journaled)

        with mock.patch("deployer.journal._hash_existing", side_effect=appearing):
            self.assert_rollback_stopped(
                journal_file,
                "  WARNING: Unexpected state for alpha during rollback",
                "  WARNING: Both alpha and alpha.deploying-bak exist during rollback",
            )
        self.assertEqual("installed by the interrupted run\n", (alpha / "SKILL.md").read_text(encoding="utf-8"))
        self.assertIn(
            "Alpha content", (self.skills_dir / "alpha.deploying-bak" / "SKILL.md").read_text(encoding="utf-8")
        )

    def test_a_backup_that_cannot_be_moved_back_stops_rollback_and_the_next_deployment_restores_it(self) -> None:
        journal_file = self.uncommitted_replacement()
        transient = self.skills_dir / "alpha.deploying-bak"
        with failing_at("move", transient):
            # The line "When recovery fails" in docs/recovery.md promises: the run, the path held, and the reason.
            self.assert_rollback_stopped(
                journal_file,
                f"  ERROR: Recovery of run {self.RUN} failed at {forward(transient)}: Access is denied",
                changes_home=RECOVERS,
            )
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assertIn("Alpha content", (transient / "SKILL.md").read_text(encoding="utf-8"))
        result = self.deploy_ok("--all")
        self.assert_lines(
            result.output, f"Recovering uncommitted run {self.RUN} (rolling back)...", "  Recovery complete."
        )
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertFalse(transient.exists())
        self.assertFalse(journal_file.exists())

    def test_an_uncommitted_run_that_preserved_a_backup_puts_it_back(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        original = hashing.hash_path(self.skills_dir / "alpha")
        destination = self.skills_dir / ".backups" / self.RUN / "alpha"
        destination.parent.mkdir(parents=True)
        (self.skills_dir / "alpha").rename(destination)
        self.write(self.skills_dir / "alpha" / "SKILL.md", "installed by the interrupted run\n")
        installed = hashing.hash_path(self.skills_dir / "alpha")
        preserve = {
            "op": "preserve",
            "root": "claude",
            "item": "alpha",
            "from": "skills/alpha.deploying-bak",
            "to": f".backups/{self.RUN}/alpha",
        }
        self.write_journal(
            self.RUN,
            backup_entry("alpha", original, retain=True, run_id=self.RUN),
            install_entry("alpha", installed),
            preserve,
        )
        result = self.deploy_ok("--all")
        self.assert_lines(
            result.output, f"Recovering uncommitted run {self.RUN} (rolling back)...", "  Recovery complete."
        )
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertFalse(destination.exists())
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())

    def test_items_already_deleted_by_hand_lose_their_ownership(self) -> None:
        self.make_source_json(shared_assets={"shared.md": "owner"})
        self.make_shared_asset("shared.md")
        self.make_agent("reviewer")
        self.make_skill("alpha", "Alpha", shared_deps=["shared.md"], agent_deps=["reviewer"])
        self.make_skill("beta", "Beta")
        self.make_config()
        self.deploy_ok("--all")
        shutil.rmtree(self.skills_dir / "beta")
        shutil.rmtree(self.agents_dir / "alpha")
        (self.skills_dir / "shared.md").unlink()
        (self.claude_agents_dir / "reviewer.md").unlink()
        preview = self.report_groups(self.deploy_ok("--dry-run", stdin="none\n").output, "DRY RUN")
        self.assertEqual(
            [
                "alpha (runtime adapter, already absent)",
                "beta (already absent)",
                "reviewer.md (agent, already absent)",
                "shared.md (shared asset, already absent)",
            ],
            preview["DROP OWNERSHIP"],
        )
        deployed = self.report_groups(self.deploy_ok(stdin="none\n").output, "DEPLOYED")
        self.assertEqual(
            [
                "alpha (runtime adapter, already absent)",
                "beta (already absent)",
                "reviewer.md (agent, already absent)",
                "shared.md (shared asset, already absent)",
            ],
            deployed["DROPPED OWNERSHIP"],
        )
        self.assertEqual(
            ["alpha (deselected or absent from source)", "beta (runtime adapter, obsolete)"], deployed["REMOVED"]
        )
        for kind in ("skills", "shared", "wrappers", "agents"):
            self.assertEqual({}, self.manifest()["sources"]["test/skills"].get(kind, {}), kind)

    def test_an_unexpected_exception_is_named_and_the_run_rolled_back(self) -> None:
        self.deployed(("alpha", "Original alpha"))
        self.make_skill("alpha", "Updated alpha")
        real_move = fsops.move

        def failing_move(source: Path, destination: Path) -> None:
            if "staging" in source.parts and destination == self.skills_dir / "alpha":
                raise RuntimeError("synthetic defect")
            real_move(source, destination)

        with mock.patch("deployer.fsops.move", side_effect=failing_move):
            result = self.deploy_fails("--all", pattern="Unexpected")
            debugged = self.deploy_fails("--all", "--debug", pattern="Unexpected")
        for run in (result, debugged):
            self.assertEqual(1, run.code)
            self.assert_refusal(run.output, "ERROR: Unexpected RuntimeError: synthetic defect", DEBUG_HINT)
            self.assert_lines(
                run.output, "Deployment failed; reconciling the current journal before exit...", "  Recovery complete."
            )
        # The traceback --debug prints is the defect's own, the cause of the refusal that names it.
        self.assertNotIn("Traceback", result.output)
        self.assertIn('raise RuntimeError("synthetic defect")', debugged.output)
        self.assertIn("The above exception was the direct cause of the following exception:", debugged.output)
        self.assertIn("Original alpha", self.skill_text("alpha"))
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertEqual([], list((self.home / ".claude" / "deployer" / "staging").iterdir()))
        self.assertFalse(self.lock_dir.exists())

    def test_a_staging_folder_the_run_cannot_delete_after_its_commit_is_named_and_the_run_finishes(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        self.make_skill("alpha", "Updated alpha")
        staging = self.home / ".claude" / "deployer" / "staging"
        real_remove = fsops.remove

        # Its journal goes first, so only the rest of the folder, holding no record, is held.
        def held_folder(path: Path) -> None:
            if path.parent == staging:
                raise denied(path)
            real_remove(path)

        with mock.patch("deployer.fsops.remove", side_effect=held_folder):
            result = self.deploy_ok("--all")
        run_id = self.manifest()["last_run_id"]
        run = staging / run_id
        self.assert_lines(
            result.output,
            f"  WARNING: Could not delete the staging folder {forward(run)}: Access is denied. It holds no journal, "
            "so the next deployment deletes it.",
        )
        self.assertNotIn("failed", result.output)
        self.assertFalse((run / "journal.jsonl").exists())
        self.assertIn("Updated alpha", self.skill_text("alpha"))
        self.deploy_ok("--all")
        self.assertFalse(run.exists())

    def test_a_finalization_failure_after_the_commit_is_completed_before_exit(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        self.write(self.skills_dir / "alpha" / "SKILL.md", "edited by hand\n")
        self.make_skill("alpha", "Updated alpha")
        staging = self.home / ".claude" / "deployer" / "staging"
        real_remove = fsops.remove
        state = {"failed": False}

        # A failed move into .backups keeps the copy beside its item, and a staging folder that cannot be deleted is
        # left named, so the run fails after the commit only where nothing may absorb it: deleting its journal.
        def failing_remove(path: Path) -> None:
            if path.parent.parent == staging and path.name == "journal.jsonl" and not state["failed"]:
                state["failed"] = True
                raise OSError("synthetic staging removal failure")
            real_remove(path)

        with mock.patch("deployer.fsops.remove", side_effect=failing_remove):
            result = self.deploy_fails(
                "--all",
                "--force-item",
                "alpha",
                pattern="synthetic staging removal failure",
                changes_home=FAILS_PARTWAY,
            )
        run_id = self.manifest()["last_run_id"]
        self.assert_refusal(
            result.output,
            "ERROR: Could not finish the deployment: synthetic staging removal failure",
            "Check that the path exists and that you can read it, then retry.",
            "Rerun with --debug to see the traceback.",
        )
        self.assert_lines(
            result.output,
            "",
            "Deployment failed; reconciling the current journal before exit...",
            f"Recovering committed run {run_id} (completing finalization)...",
            "  Recovery complete.",
        )
        self.assertEqual(
            "edited by hand\n",
            (self.skills_dir / ".backups" / run_id / "alpha" / "SKILL.md").read_text(encoding="utf-8"),
        )
        self.assertIn("Updated alpha", self.skill_text("alpha"))
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertFalse(self.lock_dir.exists())


class ReplayedRollbackTests(RecoveryTestCase):
    """A rollback replayed after an earlier one finished keeps the copy that earlier one restored, even when the run's
    staged hash equals the hash of the copy it replaced, as an adoption's does: deleting it would lose the item."""

    RUN = "20260101-000000-adopt"
    USER_TEXT = "the user's own copy\n"

    def adopted(self, root: str, pyc: bool = False) -> tuple[Path, list[dict[str, Any]]]:
        """An uncommitted run that adopted alpha, an unmanaged copy identical to its render, in root, stopped after its
        install: the user's copy moved to its transient backup and the run's identical copy in its place, as
        plan._replace moves them, with one hash in both journal entries. With pyc, the user's copy also holds a `.pyc`,
        which the hash leaves out and the run's copy does not hold. Returns alpha's path and the entries."""
        self.deployed(("beta", "Beta content"))
        if root == "claude-agents":
            alpha = self.claude_agents_dir / "alpha.md"
            self.write(alpha, self.USER_TEXT)
        else:
            alpha = self.skills_dir / "alpha"
            self.write(alpha / "SKILL.md", self.USER_TEXT)
            if pyc:
                (alpha / "user.pyc").write_bytes(b"\x00user bytecode")
        adopted_hash = hashing.hash_path(alpha)
        alpha.rename(alpha.with_name(transient_name(alpha.name)))
        if root == "claude-agents":
            self.write(alpha, self.USER_TEXT)
        else:
            self.write(alpha / "SKILL.md", self.USER_TEXT)
        self.assertEqual(adopted_hash, hashing.hash_path(alpha), "the run's copy must hash as the user's does")
        return alpha, [backup_entry(alpha.name, adopted_hash, root=root), install_entry(alpha.name, adopted_hash, root)]

    def assert_users_copy(self, alpha: Path, pyc: bool = False) -> None:
        """alpha is the user's copy, with nothing of the run's left beside it."""
        text = alpha if alpha.is_file() else alpha / "SKILL.md"
        self.assertEqual(self.USER_TEXT, text.read_text(encoding="utf-8"))
        self.assertEqual(pyc, (alpha / "user.pyc").is_file())
        self.assertFalse(alpha.with_name(transient_name(alpha.name)).exists())
        self.assertFalse(alpha.with_name(deletion_name(alpha.name)).exists())

    def assert_replay_keeps_the_restored_copy(self, root: str, pyc: bool = False) -> None:
        """The first recovery rolls alpha back, but beta's step fails, so the run stays unreconciled and its journal is
        kept; the next deployment replays the whole rollback, alpha's steps included, and keeps alpha as it was."""
        alpha, adoption = self.adopted(root, pyc)
        beta = self.skills_dir / "beta"
        original = hashing.hash_path(beta)
        beta.rename(beta.with_name(transient_name("beta")))
        self.write(beta / "SKILL.md", "installed by the interrupted run\n")
        replacement = [backup_entry("beta", original), install_entry("beta", hashing.hash_path(beta))]
        journal_file = self.write_journal(self.RUN, *adoption, *replacement)
        with failing_at("move", beta):
            self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        self.assertTrue(journal_file.is_file())
        self.assert_users_copy(alpha, pyc)
        result = self.deploy_ok("--all")
        self.assert_lines(result.output, f"Recovering uncommitted run {self.RUN} (rolling back)...")
        self.assertNotIn("WARNING", result.output)
        self.assertFalse(journal_file.exists())
        self.assert_users_copy(alpha, pyc)
        self.assertIn("Beta content", self.skill_text("beta"))

    def test_a_replayed_rollback_of_an_adopted_skill_keeps_the_copy_the_first_rollback_restored(self) -> None:
        self.assert_replay_keeps_the_restored_copy("")

    def test_a_replayed_rollback_of_an_adopted_agent_keeps_the_copy_the_first_rollback_restored(self) -> None:
        self.assert_replay_keeps_the_restored_copy("claude-agents")

    def test_a_replayed_rollback_keeps_a_restored_copy_holding_what_its_hash_leaves_out(self) -> None:
        # Nothing is deleted, so the stop for a copy holding what the hash leaves out does not apply.
        self.assert_replay_keeps_the_restored_copy("", pyc=True)

    def test_a_rollback_of_an_adoption_killed_before_its_journal_is_cleared_keeps_the_restored_copy(self) -> None:
        alpha, adoption = self.adopted("")
        journal_file = self.write_journal(self.RUN, *adoption)
        with (
            mock.patch.object(journal, "clear_run", side_effect=Killed),
            self.assertRaises(Killed),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            journal.recover_incomplete(self.paths)
        self.assertTrue(journal_file.is_file())
        self.assert_users_copy(alpha)
        result = self.deploy_ok("--all")
        self.assertIn(f"Recovering uncommitted run {self.RUN} (rolling back)...\n  Recovery complete.", result.output)
        self.assertNotIn("WARNING", result.output)
        self.assertFalse(journal_file.exists())
        self.assert_users_copy(alpha)

    def assert_replay_keeps_the_restored_copy_beside(self, intrude: Callable[[Path], object]) -> None:
        """After a finished rollback of an adoption, which put the user's copy back at alpha, intrude writes something
        at alpha's transient backup name that is not the copy the run moved there. The replay cannot tell alpha for the
        run's copy by either hash, so it keeps alpha and stops at the two names, changing nothing."""
        alpha, adoption = self.adopted("")
        fsops.remove(alpha)
        alpha.with_name(transient_name("alpha")).rename(alpha)
        journal_file = self.write_journal(self.RUN, *adoption)
        intrude(alpha.with_name(transient_name("alpha")))
        result = self.deploy_fails("--all", pattern="Recovery failed")
        self.assert_lines(
            result.output,
            f"Recovering uncommitted run {self.RUN} (rolling back)...",
            "  WARNING: Both alpha and alpha.deploying-bak exist during rollback",
        )
        self.assert_unreconciled(result.output, journal_file, committed=False)
        self.assertEqual(self.USER_TEXT, (alpha / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_replay_keeps_the_restored_copy_beside_a_transient_backup_name_holding_other_content(self) -> None:
        def intrude(transient: Path) -> None:
            self.write(transient / "SKILL.md", "written there by another program\n")

        self.assert_replay_keeps_the_restored_copy_beside(intrude)

    def test_a_replay_keeps_the_restored_copy_beside_a_transient_backup_name_holding_a_file(self) -> None:
        def intrude(transient: Path) -> None:
            self.write(transient, self.USER_TEXT)

        self.assert_replay_keeps_the_restored_copy_beside(intrude)

    def test_a_replay_keeps_the_restored_copy_beside_a_transient_backup_name_that_is_a_link(self) -> None:
        # The link reaches a folder holding the user's very copy, so only the refusal of a link tells it apart.
        def intrude(transient: Path) -> None:
            outside = self.home / "outside" / "alpha"
            self.write(outside / "SKILL.md", self.USER_TEXT)
            make_directory_link(transient, outside)

        self.assert_replay_keeps_the_restored_copy_beside(intrude)

    def test_an_adopted_copy_written_into_before_its_rename_is_kept_through_the_rollback_and_its_replay(self) -> None:
        alpha, adoption = self.adopted("")
        journal_file = self.write_journal(self.RUN, *adoption)

        def notes(copy: Path) -> None:
            self.write(copy / "notes.md", "the user's notes\n")

        for attempt in ("rollback", "replay"):
            with self.subTest(attempt=attempt), written_before_the_rename(alpha, notes):
                result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
                self.assert_lines(result.output, "  WARNING: Cannot rollback install of alpha (hash mismatch)")
                self.assert_unreconciled(result.output, journal_file, committed=False)
                self.assertEqual("the user's notes\n", (alpha / "notes.md").read_text(encoding="utf-8"))
                self.assertFalse(alpha.with_name(CHECKING).exists())

    def test_an_adopted_copy_a_killed_rollback_left_at_its_checking_name_is_kept_once_its_backup_is_gone(
        self,
    ) -> None:
        # The run's copy and the user's hash as one, so with the backup removed by hand the copy is all that is left.
        alpha, adoption = self.adopted("")
        journal_file = self.write_journal(self.RUN, *adoption)
        with killed_moving(alpha, alpha.with_name(CHECKING), after=True), self.assertRaises(Killed):
            quietly(lambda: journal.recover_incomplete(self.paths))
        shutil.rmtree(alpha.with_name(transient_name("alpha")))
        result = self.deploy_ok("--all")
        self.assertIn(f"Recovering uncommitted run {self.RUN} (rolling back)...\n  Recovery complete.", result.output)
        self.assertNotIn("WARNING", result.output)
        self.assertFalse(journal_file.exists())
        self.assert_users_copy(alpha)
        self.assertFalse(alpha.with_name(CHECKING).exists())

    def test_a_rollback_of_an_adoption_with_its_backup_beside_it_deletes_the_runs_copy_and_restores_the_backup(
        self,
    ) -> None:
        # With the transient backup still beside alpha, what stands at alpha is the run's copy, so equal hashes still
        # delete it: only the user's copy holds the `.pyc`, so finding it at alpha shows the backup was moved back.
        alpha, adoption = self.adopted("", pyc=True)
        self.assertFalse((alpha / "user.pyc").exists())
        self.write_journal(self.RUN, *adoption)
        result = self.deploy_ok("--all")
        self.assertIn(f"Recovering uncommitted run {self.RUN} (rolling back)...\n  Recovery complete.", result.output)
        self.assertNotIn("WARNING", result.output)
        self.assert_users_copy(alpha, pyc=True)


# The name a copy takes while a rollback or a finalization judges whether to delete it, pinned as its own literal.
CHECKING = ".alpha.deploying-chk"
STALE_CHECKING_STEPS = (
    "Compare it with the item beside it, keep whichever copy you want, move the other out of the root, then retry.",
    'See "Backups" in docs/recovery.md.',
)


@contextlib.contextmanager
def written_before_the_rename(copy: Path, write: Callable[[Path], object]) -> Iterator[None]:
    """Run write on copy once, as the deployer's look at what copy holds ends, the moment before it renames it."""
    real = hashing.left_out
    pending = [True]

    def left_out(path: Path) -> tuple[str, ...]:
        found = real(path)
        if path == copy and pending:
            pending.clear()
            write(copy)
        return found

    with mock.patch.object(hashing, "left_out", left_out):
        yield


@contextlib.contextmanager
def killed_moving(source: Path, destination: Path, *, after: bool) -> Iterator[None]:
    """End the process at fsops.move of source to destination: after the move when after is set, else before it."""
    real = fsops.move

    def move(moved: Path, to: Path) -> None:
        if (moved, to) == (source, destination):
            if after:
                real(moved, to)
            raise Killed
        real(moved, to)

    with mock.patch.object(fsops, "move", move):
        yield


def quietly(action: Callable[[], object]) -> None:
    """Run action, which a Killed ends, with its output dropped."""
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        action()


class CheckedRemovalTests(RecoveryTestCase):
    """A rollback deletes the copy its run installed only once that copy, renamed to `.<item>.deploying-chk`, where
    no writer that reaches it by its path can change it, still matches what the run installed and holds nothing the
    hash leaves out. A copy written into before the rename is put back and the rollback stops for it, and one a kill
    or a refused put-back leaves at that name is judged again, never deleted unread."""

    RUN = "20260101-000000-chck"
    INSTALLED = "installed by the interrupted run\n"
    NOTES = "the user's notes\n"

    def replaced(self) -> tuple[Path, Path]:
        """An uncommitted run that replaced alpha, stopped after its install. Returns alpha and the run's journal."""
        self.deployed(("alpha", "Alpha content"))
        alpha = self.skills_dir / "alpha"
        original = hashing.hash_path(alpha)
        alpha.rename(alpha.with_name(transient_name("alpha")))
        self.write(alpha / "SKILL.md", self.INSTALLED)
        installed = hashing.hash_path(alpha)
        return alpha, self.write_journal(self.RUN, backup_entry("alpha", original), install_entry("alpha", installed))

    def notes(self, copy: Path) -> None:
        self.write(copy / "notes.md", self.NOTES)

    def assert_kept_with_notes(self, copy: Path) -> None:
        self.assertEqual(self.NOTES, (copy / "notes.md").read_text(encoding="utf-8"))
        self.assertEqual(self.INSTALLED, (copy / "SKILL.md").read_text(encoding="utf-8"))

    def assert_stopped_with(self, journal_file: Path, *warnings: str) -> Result:
        result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        self.assert_lines(result.output, f"Recovering uncommitted run {self.RUN} (rolling back)...", *warnings)
        self.assert_unreconciled(result.output, journal_file, committed=False)
        return result

    def assert_nothing_beside(self, alpha: Path) -> None:
        self.assertFalse(alpha.with_name(CHECKING).exists())
        self.assertFalse(alpha.with_name(deletion_name(alpha.name)).exists())

    def test_a_file_written_into_the_copy_before_its_rename_is_put_back_and_stops_the_rollback(self) -> None:
        alpha, journal_file = self.replaced()
        with written_before_the_rename(alpha, self.notes):
            self.assert_stopped_with(
                journal_file,
                "  WARNING: Cannot rollback install of alpha (hash mismatch)",
                "  WARNING: Both alpha and alpha.deploying-bak exist during rollback",
            )
        self.assert_kept_with_notes(alpha)
        self.assert_nothing_beside(alpha)

    def test_a_pyc_written_into_the_copy_before_its_rename_is_put_back_and_stops_the_rollback(self) -> None:
        alpha, journal_file = self.replaced()
        with written_before_the_rename(alpha, lambda copy: (copy / "notes.pyc").write_bytes(b"\x00bytecode")):
            self.assert_stopped_with(
                journal_file,
                "  WARNING: Cannot rollback install of alpha: it holds notes.pyc, which the deployer's comparison "
                "leaves out",
            )
        self.assertTrue((alpha / "notes.pyc").is_file())
        self.assert_nothing_beside(alpha)

    def test_every_name_a_copy_holds_beyond_the_hash_is_named_in_its_stop(self) -> None:
        alpha, journal_file = self.replaced()

        def write(copy: Path) -> None:
            (copy / "notes.pyc").write_bytes(b"\x00bytecode")
            (copy / "other.pyc").write_bytes(b"\x00bytecode")

        with written_before_the_rename(alpha, write):
            self.assert_stopped_with(
                journal_file,
                "  WARNING: Cannot rollback install of alpha: it holds notes.pyc, other.pyc, which the deployer's "
                "comparison leaves out",
            )
        self.assert_nothing_beside(alpha)

    def test_a_name_holding_the_separator_reads_as_one_name_in_the_stop_after_the_rename(self) -> None:
        alpha, journal_file = self.replaced()

        def write(copy: Path) -> None:
            (copy / "a, b.pyc").write_bytes(b"\x00bytecode")
            (copy / "c.pyc").write_bytes(b"\x00bytecode")

        with written_before_the_rename(alpha, write):
            self.assert_stopped_with(journal_file, HOLDS_LEFT_OUT.format('"a, b.pyc", c.pyc'))
        self.assert_nothing_beside(alpha)

    def test_a_copy_that_changed_and_holds_a_pyc_is_named_as_changed(self) -> None:
        # A change is the stop's reason whatever else the copy holds: what the hash leaves out is read only once the
        # copy matches.
        alpha, journal_file = self.replaced()

        def write(copy: Path) -> None:
            self.notes(copy)
            (copy / "notes.pyc").write_bytes(b"\x00bytecode")

        with written_before_the_rename(alpha, write):
            self.assert_stopped_with(
                journal_file,
                "  WARNING: Cannot rollback install of alpha (hash mismatch)",
                "  WARNING: Both alpha and alpha.deploying-bak exist during rollback",
            )
        self.assert_kept_with_notes(alpha)
        self.assert_nothing_beside(alpha)

    def test_a_new_item_whose_changed_copy_cannot_go_back_stops_the_rollback(self) -> None:
        # With no backup to restore after it, the step itself is what stops the rollback for the copy at its
        # checking name.
        self.deployed(("beta", "Beta content"))
        agent = self.claude_agents_dir / "alpha.md"
        checking = agent.with_name(".alpha.md.deploying-chk")
        self.write(agent, self.INSTALLED)
        journal_file = self.write_journal(
            self.RUN, install_entry("alpha.md", hashing.hash_path(agent), "claude-agents")
        )
        real = fsops.move

        def move(source: Path, destination: Path) -> None:
            real(source, destination)
            if (source, destination) == (agent, checking):
                self.write(agent, "a new alpha\n")

        with (
            written_before_the_rename(agent, lambda copy: self.write(copy, self.NOTES)),
            mock.patch.object(fsops, "move", move),
        ):
            self.assert_stopped_with(
                journal_file, "  WARNING: Both alpha.md and .alpha.md.deploying-chk exist during rollback"
            )
        self.assertEqual(self.NOTES, checking.read_text(encoding="utf-8"))
        self.assertEqual("a new alpha\n", agent.read_text(encoding="utf-8"))

    def test_an_agent_file_rewritten_before_its_rename_is_put_back_and_stops_the_rollback(self) -> None:
        self.deployed(("beta", "Beta content"))
        agent = self.claude_agents_dir / "alpha.md"
        self.write(agent, self.INSTALLED)
        journal_file = self.write_journal(
            self.RUN, install_entry("alpha.md", hashing.hash_path(agent), "claude-agents")
        )
        with written_before_the_rename(agent, lambda copy: self.write(copy, self.NOTES)):
            self.assert_stopped_with(journal_file, "  WARNING: Cannot rollback install of alpha.md (hash mismatch)")
        self.assertEqual(self.NOTES, agent.read_text(encoding="utf-8"))
        self.assertFalse(agent.with_name(".alpha.md.deploying-chk").exists())

    def test_a_rollback_killed_after_it_renamed_an_unchanged_copy_deletes_it_on_the_next_recovery(self) -> None:
        alpha, journal_file = self.replaced()
        with killed_moving(alpha, alpha.with_name(CHECKING), after=True), self.assertRaises(Killed):
            quietly(lambda: journal.recover_incomplete(self.paths))
        self.assertFalse(alpha.exists())
        self.assertEqual(self.INSTALLED, (alpha.with_name(CHECKING) / "SKILL.md").read_text(encoding="utf-8"))
        result = self.deploy_ok("--all")
        self.assertIn(f"Recovering uncommitted run {self.RUN} (rolling back)...\n  Recovery complete.", result.output)
        self.assertNotIn("WARNING", result.output)
        self.assertFalse(journal_file.exists())
        self.assert_nothing_beside(alpha)
        self.assertFalse(alpha.with_name(transient_name("alpha")).exists())

    def test_a_copy_a_killed_rollback_left_at_its_checking_name_and_then_changed_is_put_back(self) -> None:
        alpha, journal_file = self.replaced()
        with killed_moving(alpha, alpha.with_name(CHECKING), after=True), self.assertRaises(Killed):
            quietly(lambda: journal.recover_incomplete(self.paths))
        self.notes(alpha.with_name(CHECKING))
        self.assert_stopped_with(
            journal_file,
            "  WARNING: Cannot rollback install of alpha (hash mismatch)",
            "  WARNING: Both alpha and alpha.deploying-bak exist during rollback",
        )
        self.assert_kept_with_notes(alpha)
        self.assert_nothing_beside(alpha)

    def test_a_rollback_killed_before_it_put_back_a_changed_copy_puts_it_back_on_the_next_recovery(self) -> None:
        alpha, journal_file = self.replaced()
        with (
            written_before_the_rename(alpha, self.notes),
            killed_moving(alpha.with_name(CHECKING), alpha, after=False),
            self.assertRaises(Killed),
        ):
            quietly(lambda: journal.recover_incomplete(self.paths))
        self.assertFalse(alpha.exists())
        self.assert_stopped_with(journal_file, "  WARNING: Cannot rollback install of alpha (hash mismatch)")
        self.assert_kept_with_notes(alpha)
        self.assert_nothing_beside(alpha)

    def put_back_refused(self) -> tuple[Path, Path]:
        """A rollback that finds alpha written into before its rename, and a new alpha made the moment after it, so
        the changed copy cannot go back: it stays at its checking name, and both copies survive."""
        alpha, journal_file = self.replaced()
        real = fsops.move

        def move(source: Path, destination: Path) -> None:
            real(source, destination)
            if (source, destination) == (alpha, alpha.with_name(CHECKING)):
                self.write(alpha / "SKILL.md", "a new alpha\n")

        with written_before_the_rename(alpha, self.notes), mock.patch.object(fsops, "move", move):
            self.assert_stopped_with(
                journal_file,
                f"  WARNING: Both alpha and {CHECKING} exist during rollback",
                "  WARNING: Both alpha and alpha.deploying-bak exist during rollback",
            )
        self.assert_kept_with_notes(alpha.with_name(CHECKING))
        self.assertEqual("a new alpha\n", (alpha / "SKILL.md").read_text(encoding="utf-8"))
        return alpha, journal_file

    def test_a_changed_copy_that_cannot_go_back_stays_at_its_checking_name_and_stops_the_rollback(self) -> None:
        self.put_back_refused()

    def test_removing_the_new_item_after_a_refused_put_back_puts_the_changed_copy_back(self) -> None:
        alpha, journal_file = self.put_back_refused()
        shutil.rmtree(alpha)
        self.assert_stopped_with(journal_file, "  WARNING: Cannot rollback install of alpha (hash mismatch)")
        self.assert_kept_with_notes(alpha)
        self.assert_nothing_beside(alpha)

    def test_restoring_the_backup_by_hand_after_a_refused_put_back_keeps_the_changed_copy(self) -> None:
        alpha, journal_file = self.put_back_refused()
        shutil.rmtree(alpha)
        alpha.with_name(transient_name("alpha")).rename(alpha)
        self.assert_stopped_with(journal_file, f"  WARNING: Both alpha and {CHECKING} exist during rollback")
        self.assert_kept_with_notes(alpha.with_name(CHECKING))
        self.assertIn("Alpha content", (alpha / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_look_at_the_checking_name_that_fails_puts_the_copy_back_and_fails_the_step(self) -> None:
        self.preview_differs = (
            "the look fails only at the checking name, which the preview reads at the name the copy stands at on disk; "
            "a real failure, a permission or a held file, goes with the copy"
        )
        alpha, journal_file = self.replaced()
        checking = alpha.with_name(CHECKING)
        with failing_at("left_out", checking, module="deployer.hashing"):
            result = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        self.assert_lines(
            result.output, f"  ERROR: Recovery of run {self.RUN} failed at {forward(checking)}: Access is denied"
        )
        self.assertTrue(journal_file.is_file())
        self.assertEqual(self.INSTALLED, (alpha / "SKILL.md").read_text(encoding="utf-8"))
        self.assert_nothing_beside(alpha)

    def test_a_copy_left_at_its_checking_name_by_a_failed_look_and_put_back_is_deleted_by_the_next_recovery(
        self,
    ) -> None:
        alpha, journal_file = self.replaced()
        checking = alpha.with_name(CHECKING)
        with failing_at("left_out", checking, module="deployer.hashing"), failing_at("move", checking):
            stopped = self.deploy_fails("--all", pattern="Recovery failed", changes_home=RECOVERS)
        # The backup waits beside alpha rather than taking the path the copy at the checking name goes back to.
        self.assertIn(
            "  WARNING: Cannot restore alpha while .alpha.deploying-chk exists during rollback",
            stopped.output.splitlines(),
        )
        self.assertTrue(alpha.with_name(transient_name("alpha")).is_dir())
        self.assertFalse(alpha.exists())
        self.assertTrue(checking.is_dir())
        result = self.deploy_ok("--all")
        self.assertIn(f"Recovering uncommitted run {self.RUN} (rolling back)...\n  Recovery complete.", result.output)
        self.assertFalse(journal_file.exists())
        self.assert_nothing_beside(alpha)

    def test_a_stale_copy_at_a_checking_name_refuses_the_deployment_and_the_dry_run_of_its_item(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        stale = self.skills_dir / CHECKING
        self.write(stale / "SKILL.md", "left by an earlier run\n")
        refusal = f"ERROR: Refusing to deploy 'alpha': a copy the deployer was checking is at {forward(stale)}"
        for arguments in (("--all",), ("--all", "--dry-run")):
            with self.subTest(arguments=arguments):
                result = self.deploy_fails(*arguments, pattern=re.escape(refusal))
                self.assert_refusal(result.output, refusal, *STALE_CHECKING_STEPS)
        self.assertEqual("left by an earlier run\n", (stale / "SKILL.md").read_text(encoding="utf-8"))


class UnkeptBackupTests(RecoveryTestCase):
    """A backup the run does not keep is deleted only while it matches the hash the plan recorded; otherwise kept."""

    RUN = "20260101-000000-unkp"
    EDIT = "edited during the deployment\n"

    def edited_before_its_move(self, item: str) -> mock._patch[mock.MagicMock | mock.AsyncMock]:
        """Edit an item after the plan read its hash and just before the move that makes it a transient backup."""
        real_move = fsops.move

        def move(source: Path, destination: Path) -> None:
            if destination == self.skills_dir / f"{item}.deploying-bak":
                self.write(source / "SKILL.md", self.EDIT)
            real_move(source, destination)

        return mock.patch("deployer.fsops.move", side_effect=move)

    def assert_kept(self, output: str, item: str, run_id: str) -> None:
        self.assert_lines(
            output,
            f"  WARNING: {item} changed after run {run_id} planned it, so its previous copy was kept at "
            f".backups/{run_id}/{item} instead of being deleted.",
            "BACKED UP (1):",
            f"  {item}: .backups/{run_id}/{item}",
        )
        self.assertEqual(
            self.EDIT, (self.skills_dir / ".backups" / run_id / item / "SKILL.md").read_text(encoding="utf-8")
        )
        self.assertFalse((self.skills_dir / f"{item}.deploying-bak").exists())

    def test_an_update_keeps_a_copy_edited_between_the_plan_and_the_move(self) -> None:
        self.deployed(("alpha", "Original alpha"))
        self.make_skill("alpha", "Updated alpha")
        with self.edited_before_its_move("alpha"):
            result = self.deploy_ok("--all")
        self.assert_kept(result.output, "alpha", self.manifest()["last_run_id"])
        self.assertIn("Updated alpha", self.skill_text("alpha"))

    def test_a_removal_keeps_a_copy_edited_between_the_plan_and_the_move(self) -> None:
        self.deployed(("alpha", "Alpha content"), ("obsolete", "Original obsolete"))
        self.remove_skill("obsolete")
        with self.edited_before_its_move("obsolete"):
            result = self.deploy_ok("--all")
        self.assert_kept(result.output, "obsolete", self.manifest()["last_run_id"])
        self.assertFalse((self.skills_dir / "obsolete").exists())
        self.assertNotIn("obsolete", self.owned("skills"))

    def test_an_unchanged_copy_is_deleted(self) -> None:
        self.deployed(("alpha", "Original alpha"))
        self.make_skill("alpha", "Updated alpha")
        result = self.deploy_ok("--all")
        self.assertNotIn("BACKED UP", result.output)
        self.assertNotIn("WARNING", result.output)
        self.assertFalse((self.skills_dir / ".backups").exists())
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())

    def test_a_run_killed_while_keeping_an_edited_copy_keeps_it_on_recovery(self) -> None:
        self.deployed(("alpha", "Original alpha"))
        self.make_skill("alpha", "Updated alpha")
        with (
            self.edited_before_its_move("alpha"),
            self.killed_while_journaling("preserve", "alpha"),
            self.assertRaises(SystemExit),
        ):
            self.deploy("--all", changes_home=FAILS_PARTWAY)
        run_id = self.manifest()["last_run_id"]
        self.assertEqual(self.EDIT, (self.skills_dir / "alpha.deploying-bak" / "SKILL.md").read_text(encoding="utf-8"))
        result = self.deploy_ok("--all", probe=lambda pid: platform_support.ProcessStatus(False, None))
        self.assert_lines(
            result.output,
            f"Recovering committed run {run_id} (completing finalization)...",
            f"  WARNING: alpha changed after run {run_id} planned it, so its previous copy was kept at "
            f".backups/{run_id}/alpha instead of being deleted.",
            f"  Preserved backup: alpha -> .backups/{run_id}/alpha",
            "  Recovery complete.",
        )
        self.assertEqual(
            self.EDIT, (self.skills_dir / ".backups" / run_id / "alpha" / "SKILL.md").read_text(encoding="utf-8")
        )
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertIn("Updated alpha", self.skill_text("alpha"))

    def committed_with_unkept_backup(self, changed: bool) -> Path:
        """A committed run interrupted before it deleted the backup of an item it updated, edited if changed."""
        self.deployed(("alpha", "Alpha content"))
        transient = self.skills_dir / "alpha.deploying-bak"
        self.write(transient / "SKILL.md", "previous alpha\n")
        backup_hash = hashing.hash_path(transient)
        if changed:
            self.write(transient / "SKILL.md", self.EDIT)
        self.commit(self.RUN)
        return self.write_journal(
            self.RUN,
            backup_entry("alpha", backup_hash),
            install_entry("alpha", hashing.hash_path(self.skills_dir / "alpha")),
        )

    def test_committed_recovery_deletes_an_unchanged_backup(self) -> None:
        self.committed_with_unkept_backup(changed=False)
        result = self.deploy_ok("--all")
        self.assert_lines(result.output, f"Recovering committed run {self.RUN} (completing finalization)...")
        self.assertNotIn("Preserved backup", result.output)
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertFalse((self.skills_dir / ".backups").exists())

    def test_committed_recovery_keeps_a_changed_backup(self) -> None:
        self.committed_with_unkept_backup(changed=True)
        result = self.deploy_ok("--all")
        self.assert_lines(
            result.output,
            f"  WARNING: alpha changed after run {self.RUN} planned it, so its previous copy was kept at "
            f".backups/{self.RUN}/alpha instead of being deleted.",
            f"  Preserved backup: alpha -> .backups/{self.RUN}/alpha",
            "  Recovery complete.",
        )
        self.assertEqual(
            self.EDIT, (self.skills_dir / ".backups" / self.RUN / "alpha" / "SKILL.md").read_text(encoding="utf-8")
        )
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())

    def test_a_changed_backup_whose_permanent_destination_exists_is_kept_beside_its_item(self) -> None:
        journal_file = self.committed_with_unkept_backup(changed=True)
        destination = self.skills_dir / ".backups" / self.RUN / "alpha"
        self.write(destination / "SKILL.md", "already there\n")
        result = self.deploy_fails("--all", pattern="transient backup already exists", changes_home=RECOVERS)
        self.assertIn(f"Something is already at {forward(destination)}", result.output)
        # Only the warning that says where the copy is: none names .backups, which holds a different copy.
        self.assertNotIn("instead of being deleted", result.output)
        self.assertFalse(journal_file.exists())
        self.assertEqual(self.EDIT, (self.skills_dir / "alpha.deploying-bak" / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual("already there\n", (destination / "SKILL.md").read_text(encoding="utf-8"))


class TornJournalTests(RecoveryTestCase):
    """A last journal line with no newline was cut off before its change began, so recovery drops it."""

    def staging_runs(self) -> list[Path]:
        return sorted((self.home / ".claude" / "deployer" / "staging").iterdir())

    def test_a_run_killed_while_journaling_an_install_is_rolled_back(self) -> None:
        self.deployed(("alpha", "Original alpha"))
        self.make_skill("alpha", "Updated alpha")
        with self.killed_while_journaling("install", "alpha"), self.assertRaises(SystemExit):
            self.deploy("--all", changes_home=FAILS_PARTWAY)
        [run] = self.staging_runs()
        text = (run / "journal.jsonl").read_text(encoding="utf-8")
        torn = text.split("\n")[-1]
        self.assertTrue(torn.startswith('{"op":"install"'), text)
        self.assertTrue((self.skills_dir / "alpha.deploying-bak").is_dir())
        self.assertFalse((self.skills_dir / "alpha").exists())
        preview = self.deploy_ok("--all", "--dry-run")
        self.assertIn(f"Pending recovery: the next deployment will recover run {run.name}.", preview.output)
        result = self.deploy_ok("--all", probe=lambda pid: platform_support.ProcessStatus(False, None))
        self.assert_lines(
            result.output,
            f"  WARNING: Dropped the unterminated last line of run {run.name}'s journal; the run stopped while "
            f"writing it, before the change it records: {torn}",
            f"Recovering uncommitted run {run.name} (rolling back)...",
            "  Recovery complete.",
        )
        self.assertIn("Updated alpha", self.skill_text("alpha"))
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertFalse(run.exists())

    def test_a_journal_holding_only_a_torn_line_is_removed(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        self.make_skill("alpha", "Updated alpha")
        with self.killed_while_journaling("backup", "alpha"), self.assertRaises(SystemExit):
            self.deploy("--all", changes_home=FAILS_PARTWAY)
        [run] = self.staging_runs()
        self.assertIn("Alpha content", self.skill_text("alpha"))
        result = self.deploy_ok("--all", probe=lambda pid: platform_support.ProcessStatus(False, None))
        self.assertIn(f"Dropped the unterminated last line of run {run.name}'s journal", result.output)
        self.assertFalse(run.exists())
        self.assertIn("Updated alpha", self.skill_text("alpha"))

    def test_a_torn_line_before_the_last_still_stops_recovery(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        run_id = "20260101-000000-torn"
        original = hashing.hash_path(self.skills_dir / "alpha")
        torn = '{"op":"install","item":"alpha"'
        journal_file = self.staging_run(run_id) / "journal.jsonl"
        self.write(journal_file, journal_line(backup_entry("alpha", original)) + torn + "\n" + torn)
        preview = self.deploy_fails("--all", "--dry-run", pattern="cannot be recovered automatically")
        self.assertIn(f"ERROR: Run {run_id} cannot be recovered automatically", preview.output)
        result = self.deploy_fails("--all", pattern="Recovery failed")
        self.assert_lines(result.output, f"  ERROR: Malformed journal entry in run {run_id}: {torn}")
        self.assertNotIn("Dropped the unterminated", result.output)
        self.assertTrue(journal_file.is_file())
        self.assertIn("Alpha content", self.skill_text("alpha"))


class DryRunRecoveryTests(RecoveryTestCase):
    """A dry run after an interrupted deployment says what the next deployment will recover instead of planning."""

    def interrupted(self, run_id: str) -> Path:
        """An uncommitted run killed after it moved alpha aside and installed its replacement."""
        original = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / "alpha.deploying-bak")
        self.write(self.skills_dir / "alpha" / "SKILL.md", "installed by the interrupted run\n")
        installed = hashing.hash_path(self.skills_dir / "alpha")
        return self.write_journal(run_id, backup_entry("alpha", original), install_entry("alpha", installed))

    def test_a_dry_run_names_the_run_the_next_deployment_will_recover(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        journal_file = self.interrupted("20260101-000000-kill")
        result = self.deploy_ok("--all", "--dry-run")
        # The notice stands apart, a blank line before and after it.
        lines = result.output.splitlines()
        at = lines.index("Pending recovery: the next deployment will recover run 20260101-000000-kill.")
        self.assertEqual(
            [
                "",
                "Pending recovery: the next deployment will recover run 20260101-000000-kill.",
                "The dry run stops here: recovery changes what is installed, so a preview before it would be wrong.",
                'See "Interrupted deployments" in docs/recovery.md.',
                "",
            ],
            lines[at - 1 : at + 4],
        )
        self.assertNotIn("Resolve or remove the stale backup", result.output)
        self.assertNotIn("DRY RUN", result.output)
        self.assertTrue(journal_file.is_file())
        self.assertTrue((self.skills_dir / "alpha.deploying-bak").is_dir())
        self.assertIn("installed by the interrupted run", self.skill_text("alpha"))
        result = self.deploy_ok("--all")
        self.assertIn("Recovering uncommitted run 20260101-000000-kill (rolling back)...", result.output)
        self.assertIn("Alpha content", self.skill_text("alpha"))

    def test_a_dry_run_says_when_the_next_deployment_cannot_recover_a_run(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        self.interrupted("20260101-000000-kill")
        self.write(self.staging_run("20260101-000001-bad1") / "journal.jsonl", '{"op":"backup"\n')
        result = self.deploy_fails("--all", "--dry-run", pattern="cannot be recovered automatically")
        self.assertIn(
            "Pending recovery: the next deployment will recover run 20260101-000000-kill.\n"
            "ERROR: Run 20260101-000001-bad1 cannot be recovered automatically; the next deployment will stop until "
            "it is reconciled by hand.\n"
            "The dry run stops here: recovery changes what is installed, so a preview before it would be wrong.\n"
            f"{SEE_RECOVERY_FAILED}\n",
            result.output,
        )

    def test_staging_runs_with_nothing_to_recover_do_not_stop_a_dry_run(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        self.staging_run("20260101-000000-none")
        self.write(self.staging_run("20260101-000001-empty") / "journal.jsonl", "")
        result = self.deploy_ok("--all", "--dry-run")
        self.assertIn("=== DRY RUN ===", result.output)
        self.assertNotIn("Pending recovery", result.output)


class MigrationTests(DeployerTestCase):
    def old_source_with_agent(self, bundles: dict[str, Any] | None = None, *arguments: str) -> None:
        """Deploy alpha, its runtime adapter, and its agent from test/old, then make this source define them."""
        self.make_source_json("test/old", bundles=bundles)
        self.make_agent("reviewer")
        self.make_skill("alpha", "Alpha", agent_deps=["reviewer"])
        self.make_config("test/old")
        self.deploy_from(self.snapshot_source("old"), "--all", *arguments)
        self.make_source_json(bundles=bundles)
        self.make_config()

    def test_migration_transfers_runtime_adapters_and_agents(self) -> None:
        self.old_source_with_agent()
        result = self.deploy_ok("--migrate-from", "test/old")
        # The adapter moves with its skill, so the report folds its line into the skill's, as every report does.
        self.assertEqual(["alpha", "reviewer.md (agent)"], self.report_groups(result.output, "MIGRATED")["MIGRATED"])
        self.assertIn("alpha", self.owned("wrappers"))
        self.assertIn("reviewer.md", self.owned("agents"))
        self.assertNotIn("test/old", self.manifest()["sources"])
        deployed = self.report_groups(self.deploy_ok("--all").output, "DEPLOYED")
        self.assertEqual(["alpha", "reviewer.md (agent)"], deployed["UNCHANGED"])

    def old_source_that_shipped_finders_ds_store(self) -> Path:
        """Deploy alpha from test/old as a deployer that read Finder's .DS_Store as the skill's own did, shipping the
        file and recording a hash counting it, then make this source define alpha. The deployed copy's .DS_Store."""
        self.make_source_json("test/old")
        self.make_skill("alpha", "Alpha")
        stored = self.source / "skills" / "alpha" / ".DS_Store"
        stored.write_bytes(FINDER_BYTES)
        self.make_config("test/old")
        with mock.patch("ds_store.is_ds_store", return_value=False):
            self.deploy_from(self.snapshot_source("old"), "--all")
        stored.unlink()
        self.make_source_json()
        self.make_config()
        return self.skills_dir / "alpha" / ".DS_Store"

    def test_a_copy_deployed_with_finders_ds_store_before_it_was_left_out_is_migrated(self) -> None:
        deployed = self.old_source_that_shipped_finders_ds_store()
        self.assertEqual(FINDER_BYTES, deployed.read_bytes())
        recorded = self.owned("skills", "test/old")["alpha"]["hash"]
        self.assertNotEqual(hashing.hash_path(deployed.parent), recorded)
        result = self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(["alpha"], self.report_groups(result.output, "MIGRATED")["MIGRATED"])
        self.assertNotIn("test/old", self.manifest()["sources"])
        # The migration moves the entry as it was recorded, and the next deployment, which judges the copy unmodified
        # too, records the hash leaving the file out.
        self.assertEqual(recorded, self.owned("skills")["alpha"]["hash"])
        groups = self.report_groups(self.deploy_ok("--all").output, "DEPLOYED")
        self.assertEqual(["alpha"], groups["UNCHANGED"])
        self.assertEqual(hashing.hash_path(deployed.parent), self.owned("skills")["alpha"]["hash"])

    def test_a_copy_holding_finders_ds_store_that_its_user_edited_is_not_migrated(self) -> None:
        deployed = self.old_source_that_shipped_finders_ds_store()
        self.append(deployed.parent / "SKILL.md", "edited by the user\n")
        self.assertEqual(FINDER_BYTES, deployed.read_bytes())
        before = self.manifest_file.read_bytes()
        self.deploy_fails("--migrate-from", "test/old", pattern="'alpha': destination differs from the old manifest")
        self.assertEqual(before, self.manifest_file.read_bytes())

    def test_migrating_a_copy_holding_no_finders_ds_store_never_computes_the_hash_counting_one(self) -> None:
        self.old_source_with_agent()
        notes = self.skills_dir / "alpha" / ".DS_Store"
        with mock.patch.object(hashing, "hash_counting_ds_store", side_effect=AssertionError("computed")):
            # A file of that name Finder did not write is the user's own, and an edit like any other.
            notes.write_bytes(b"my own notes\n")
            self.deploy_fails("--migrate-from", "test/old", pattern="destination differs from the old manifest")
            notes.unlink()
            self.deploy_ok("--migrate-from", "test/old")

    def test_a_migration_from_an_entry_with_a_malformed_hash_or_an_unsafe_shared_name_is_refused_on_load(self) -> None:
        self.old_source_with_agent()
        original = self.manifest()
        valid_hash = original["sources"]["test/old"]["skills"]["alpha"]["hash"]
        cases = (
            ("skills", "alpha", {**original["sources"]["test/old"]["skills"]["alpha"], "hash": "nothex"}),
            (
                "skills",
                "alpha",
                {
                    key: value
                    for key, value in original["sources"]["test/old"]["skills"]["alpha"].items()
                    if key != "hash"
                },
            ),
            ("shared", "../x", {"hash": valid_hash, "role": "owner"}),
            ("shared", "a/b", {"hash": valid_hash, "role": "owner"}),
        )
        for kind, name, value in cases:
            with self.subTest(kind=kind, name=name, value=value):
                data = json.loads(json.dumps(original))
                data["sources"]["test/old"].setdefault(kind, {})[name] = value
                self.write_manifest(data)
                self.deploy_fails(
                    "--migrate-from",
                    "test/old",
                    pattern=re.escape(f"ERROR: Manifest entry is malformed: source 'test/old' {kind} '{name}'"),
                )
        self.write_manifest(original)

    def test_a_shared_entry_that_records_no_role_reads_as_its_owner_s(self) -> None:
        # One reading of a missing role, wherever the deployer reads it: load accepts it, ownership reads it, and
        # shared_role, which the plan and migration read, gives it.
        recorded = {"hash": "sha256:" + "0" * 64}
        self.write_manifest(
            {"manifest_version": manifest.MANIFEST_VERSION, "sources": {"test/old": {"shared": {"d.md": recorded}}}}
        )
        loaded = manifest.load(self.paths.manifest_file)
        self.assertEqual({"d.md": "owner"}, loaded.ownership("test/old").shared_roles)
        self.assertEqual("owner", manifest.shared_role(recorded))
        self.assertEqual("dependency", manifest.shared_role({**recorded, "role": "dependency"}))

    def test_a_fully_migrated_source_that_requested_a_bundle_leaves_the_manifest(self) -> None:
        self.old_source_with_agent(bundles={"pack": {"members": ["alpha"]}})
        self.assertEqual(["pack"], self.manifest()["sources"]["test/old"]["requested_bundles"])
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(["test/skills"], list(self.manifest()["sources"]))
        result = self.deploy_ok("--all")
        self.assertIn("  pack (bundle)\n", result.output)

    def test_a_requested_opt_in_bundle_moves_with_its_members_and_stays_in_all(self) -> None:
        self.old_source_with_agent({"pack": {"members": ["alpha"], "opt_in": True}}, "--include", "pack")
        self.make_skill("beta", "Beta")
        self.assertEqual(["pack"], self.manifest()["sources"]["test/old"]["requested_bundles"])
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(["test/skills"], list(self.manifest()["sources"]))
        self.assertEqual(["pack"], self.manifest()["sources"]["test/skills"]["requested_bundles"])
        result = self.deploy_ok("--all")
        self.assertIn("Selected 2 items (2 skills):\n  pack (bundle)\n    alpha\n  beta\n", result.output)
        self.assertEqual(["alpha", "beta"], sorted(self.owned("skills")))

    def test_a_bundle_request_follows_a_moved_member_this_source_makes_an_opt_in_skill_of_its_own(self) -> None:
        self.old_source_with_agent({"pack": {"members": ["alpha"], "opt_in": True}}, "--include", "pack")
        self.assertEqual({"pack": ["alpha"]}, self.manifest()["sources"]["test/old"]["requested_bundle_members"])
        self.make_source_json()
        self.make_skill("alpha", "Alpha", agent_deps=["reviewer"], opt_in=True)
        self.deploy_ok("--migrate-from", "test/old")
        entry = self.manifest()["sources"]["test/skills"]
        self.assertEqual([], entry["requested_bundles"])
        self.assertEqual({}, entry["requested_bundle_members"])
        self.assertEqual(["alpha"], entry["requested_skills"])
        self.assertRegex(self.deploy("--dry-run", stdin="\n").output, r"(?m)^  \[\*\] [0-9]+\. alpha \(opt-in\)$")
        result = self.deploy_ok("--all")
        self.assertIn("Selected 1 item (1 skill):\n  alpha\n", result.output)
        self.assertEqual({"UNCHANGED": ["alpha", "reviewer.md (agent)"]}, self.report_groups(result.output, "DEPLOYED"))

    def test_a_bundle_request_follows_a_moved_member_into_the_bundle_this_source_puts_it_in(self) -> None:
        self.old_source_with_agent({"pack": {"members": ["alpha"], "opt_in": True}}, "--include", "pack")
        self.make_source_json(bundles={"group": {"members": ["alpha", "beta"], "opt_in": True}})
        self.make_skill("beta", "Beta")
        self.deploy_ok("--migrate-from", "test/old")
        entry = self.manifest()["sources"]["test/skills"]
        self.assertEqual(["group"], entry["requested_bundles"])
        self.assertEqual({"group": ["alpha", "beta"]}, entry["requested_bundle_members"])
        self.assertEqual([], entry["requested_skills"])
        result = self.deploy_ok("--all")
        self.assertIn("Selected 1 item (2 skills):\n  group (bundle)\n    alpha\n    beta\n", result.output)
        self.assertEqual(
            {"INSTALLED": ["beta"], "UNCHANGED": ["alpha", "reviewer.md (agent)"]},
            self.report_groups(result.output, "DEPLOYED"),
        )

    def test_a_bundle_request_stays_with_the_old_source_when_none_of_its_members_moves(self) -> None:
        # The old source's pack holds gamma alone, which this source does not define, so gamma stays and keeps the old
        # entry; alpha, deployed on its own, moves. This source names a different pack, which the request must not join.
        self.make_skill("gamma", "Gamma")
        self.old_source_with_agent({"pack": {"members": ["gamma"], "opt_in": True}}, "--include", "pack")
        self.remove_skill("gamma")
        self.make_source_json(bundles={"pack": {"members": ["beta"], "opt_in": True}})
        self.make_skill("beta", "Beta")
        self.deploy_ok("--migrate-from", "test/old")
        sources = self.manifest()["sources"]
        self.assertEqual(["alpha"], sorted(sources["test/skills"]["skills"]))
        self.assertEqual([], sources["test/skills"]["requested_bundles"])
        self.assertEqual(["gamma"], sorted(sources["test/old"]["skills"]))
        self.assertEqual(["pack"], sources["test/old"]["requested_bundles"])
        self.assertEqual({"pack": ["gamma"]}, sources["test/old"]["requested_bundle_members"])
        self.assertNotIn("pack (bundle)", self.deploy_ok("--all", "--dry-run").output)

    def drop_bundle_members(self) -> None:
        """Rewrite every manifest entry as a deployer that recorded no bundle members wrote it.

        The deployment that records members writes the same entry with requested_bundle_members beside the requests,
        so an entry without it is one a release before that deployment wrote.
        """
        data = self.manifest()
        for entry in data["sources"].values():
            del entry["requested_bundle_members"]
        self.write_manifest(data)

    def migrate_as_before_members_were_recorded(self, old: str) -> None:
        """Move everything the old source owns into this source's entry as --migrate-from did before bundle members
        were recorded: the new entry carried each skill the old one requested on its own, and no bundle request, since
        a bundle whose members were installed counted as chosen then. That migration deployed nothing, so the entry
        stays as it wrote it until the next deployment.
        """
        data = self.manifest()
        old_entry = data["sources"].pop(old)
        entry: dict[str, object] = {
            "source_dir": platform_support.normalize(self.source),
            "deployed_at": None,
            "requested_bundles": [],
            "requested_skills": [name for name in old_entry["requested_skills"] if name in old_entry["skills"]],
            **{kind.key: old_entry[kind.key] for kind in KINDS},
        }
        data["sources"]["test/skills"] = entry
        self.write_manifest(data)

    def kept_by_all(self, selected: str, kept: list[str]) -> None:
        """A plain --all, dry run and deployment alike, selects what is given and reports every kept item UNCHANGED."""
        for arguments, title in ((("--all", "--dry-run"), "DRY RUN"), (("--all",), "DEPLOYED")):
            with self.subTest(title=title):
                output = self.deploy_ok(*arguments).output
                self.assertIn(selected, output)
                self.assertEqual({"UNCHANGED": kept}, self.report_groups(output, title))

    def requests(self) -> tuple[list[str], dict[str, list[str]], list[str]]:
        entry = self.manifest()["sources"]["test/skills"]
        return entry["requested_bundles"], entry["requested_bundle_members"], entry["requested_skills"]

    def test_a_bundle_an_earlier_migration_recorded_no_request_for_stays_in_all(self) -> None:
        self.old_source_with_agent({"pack": {"members": ["alpha"], "opt_in": True}}, "--include", "pack")
        self.migrate_as_before_members_were_recorded("test/old")
        menu = self.deploy("--dry-run", stdin="\n").output
        self.assertRegex(menu, r"(?m)^  \[\*\] [0-9]+\. pack \(bundle, opt-in\)$")
        self.kept_by_all("Selected 1 item (1 skill):\n  pack (bundle)\n    alpha\n", ["alpha", "reviewer.md (agent)"])
        self.assertEqual((["pack"], {"pack": ["alpha"]}, []), self.requests())

    def test_a_skill_an_earlier_migration_recorded_no_request_for_stays_in_all_as_an_opt_in_root(self) -> None:
        self.old_source_with_agent({"pack": {"members": ["alpha"], "opt_in": True}}, "--include", "pack")
        self.make_source_json()
        self.make_skill("alpha", "Alpha", agent_deps=["reviewer"], opt_in=True)
        self.migrate_as_before_members_were_recorded("test/old")
        self.kept_by_all("Selected 1 item (1 skill):\n  alpha\n", ["alpha", "reviewer.md (agent)"])
        self.assertEqual(([], {}, ["alpha"]), self.requests())

    def test_a_request_recorded_without_members_follows_a_moved_member_into_a_renamed_bundle(self) -> None:
        self.old_source_with_agent({"pack": {"members": ["alpha"], "opt_in": True}}, "--include", "pack")
        self.drop_bundle_members()
        self.make_source_json(bundles={"kit": {"members": ["alpha"], "opt_in": True}})
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual((["kit"], {"kit": ["alpha"]}, []), self.requests())
        self.kept_by_all("Selected 1 item (1 skill):\n  kit (bundle)\n    alpha\n", ["alpha", "reviewer.md (agent)"])

    def test_a_request_recorded_without_members_follows_a_moved_member_this_source_offers_on_its_own(self) -> None:
        self.old_source_with_agent({"pack": {"members": ["alpha"], "opt_in": True}}, "--include", "pack")
        self.drop_bundle_members()
        self.make_source_json()
        self.make_skill("alpha", "Alpha", agent_deps=["reviewer"], opt_in=True)
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(([], {}, ["alpha"]), self.requests())
        self.kept_by_all("Selected 1 item (1 skill):\n  alpha\n", ["alpha", "reviewer.md (agent)"])

    def test_a_migration_counts_no_skill_installed_only_as_a_dependency_as_chosen(self) -> None:
        self.make_source_json("test/old", bundles={"pack": {"members": ["alpha"], "opt_in": True}})
        self.make_skill("alpha", "Alpha", skill_deps=["beta"])
        self.make_skill("beta", "Beta", opt_in=True)
        self.make_config("test/old")
        self.deploy_from(self.snapshot_source("old"), "--all", "--include", "pack")
        self.drop_bundle_members()
        # This source puts the old dependency in a bundle of the old name and offers alpha on its own.
        self.make_source_json(bundles={"pack": {"members": ["beta"], "opt_in": True}})
        self.make_skill("alpha", "Alpha", skill_deps=["beta"], opt_in=True)
        self.make_skill("beta", "Beta")
        self.make_config()
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(([], {}, ["alpha"]), self.requests())
        menu = self.deploy("--dry-run", stdin="\n").output
        self.assertRegex(menu, r"(?m)^  \[ \] [0-9]+\. pack \(bundle, opt-in\)$")
        self.kept_by_all("Selected 1 item (2 skills):\n  alpha\n    beta (dependency)\n", ["alpha", "beta"])

    def test_a_migration_into_a_requested_bundle_keeps_the_members_its_request_recorded(self) -> None:
        self.old_source_with_agent({"pack": {"members": ["alpha"], "opt_in": True}}, "--include", "pack")
        self.remove_skill("alpha")
        self.make_source_json(bundles={"kit": {"members": ["b", "c"], "opt_in": True}})
        self.make_skill("b", "B")
        self.make_skill("c", "C")
        self.deploy_ok("--all", "--include", "kit")
        # The source moves c out of the bundle and alpha into it, so --all refuses alpha until it is migrated.
        self.make_source_json(bundles={"kit": {"members": ["alpha", "b"], "opt_in": True}})
        self.make_skill("alpha", "Alpha", agent_deps=["reviewer"])
        self.make_skill("c", "C", opt_in=True)
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual((["kit"], {"kit": ["alpha", "b", "c"]}, []), self.requests())
        self.kept_by_all(
            "Selected 2 items (3 skills):\n  kit (bundle)\n    alpha\n    b\n  c\n",
            ["alpha", "b", "c", "reviewer.md (agent)"],
        )

    def pack_from_the_old_source(self, bundles: dict[str, Any] | None = None, include: tuple[str, ...] = ()) -> Path:
        """Deploy opt-in bundle pack [alpha, beta] from test/old by request, beside the other bundles given, of which
        those include names are requested too. Return the old source."""
        self.make_source_json(
            "test/old", bundles={"pack": {"members": ["alpha", "beta"], "opt_in": True}, **(bundles or {})}
        )
        self.make_skill("alpha", "Alpha")
        self.make_skill("beta", "Beta")
        self.make_config("test/old")
        old = self.snapshot_source("old")
        self.deploy_from(old, "--all", *(argument for name in ("pack", *include) for argument in ("--include", name)))
        return old

    def pack_from_a_version_7_entry(self, requested: list[str]) -> Path:
        """Deploy opt-in bundle pack [alpha, beta] from test/old by request, and rewrite the manifest as the last
        deployer to write version 7 left it, with these bundle requests. Return the old source.
        """
        old = self.pack_from_the_old_source()
        self.rewrite_as_version_7(requested, "test/old")
        return old

    def test_a_migration_from_a_version_7_entry_carries_its_bundle_request_into_a_renamed_bundle(self) -> None:
        self.pack_from_a_version_7_entry(["pack"])
        self.make_source_json(bundles={"kit": {"members": ["alpha", "beta"], "opt_in": True}})
        self.make_config()
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(["test/skills"], list(self.manifest()["sources"]))
        self.assertEqual((["kit"], {"kit": ["alpha", "beta"]}, []), self.requests())
        self.kept_by_all("Selected 1 item (2 skills):\n  kit (bundle)\n    alpha\n    beta\n", ["alpha", "beta"])

    def test_a_migration_from_a_version_7_entry_carries_a_request_an_earlier_migration_left_out(self) -> None:
        self.pack_from_a_version_7_entry([])
        self.make_source_json(bundles={"pack": {"members": ["alpha", "beta"], "opt_in": True}})
        self.make_config()
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual((["pack"], {"pack": ["alpha", "beta"]}, []), self.requests())
        self.kept_by_all("Selected 1 item (2 skills):\n  pack (bundle)\n    alpha\n    beta\n", ["alpha", "beta"])

    def test_a_skill_an_entry_without_members_stood_for_stays_chosen_when_the_source_makes_it_a_dependency(
        self,
    ) -> None:
        # The entry records no dependency between the bundle's members; the source now declares beta alpha's
        # dependency. Read from the source alone, beta would stand for no request, lose its menu mark, and be kept only
        # as alpha's dependency.
        self.pack_from_the_old_source()
        self.migrate_as_before_members_were_recorded("test/old")
        self.make_source_json()
        self.make_skill("alpha", "Alpha", skill_deps=["beta"], opt_in=True)
        self.make_skill("beta", "Beta", opt_in=True)
        self.make_config()
        menu = self.deploy("--dry-run", stdin="\n").output
        self.assertRegex(menu, r"(?m)^  \[\*\] [0-9]+\. alpha \(opt-in\)$")
        self.assertRegex(menu, r"(?m)^  \[\*\] [0-9]+\. beta \(opt-in\)$")
        self.kept_by_all("Selected 2 items (2 skills):\n  alpha\n    beta (dependency)\n  beta\n", ["alpha", "beta"])
        self.assertEqual(([], {}, ["alpha", "beta"]), self.requests())

    def test_a_migration_carries_a_bundle_request_beside_a_skill_preserved_through_the_version_8_upgrade(self) -> None:
        self.make_skill("everyday", "Everyday")
        self.pack_from_the_old_source()
        self.rewrite_as_preserved_through_the_upgrade("everyday", "test/old")
        self.assertEqual(["alpha", "beta"], self.owned("skills", "test/old")["everyday"]["skill_deps"])
        self.make_source_json(bundles={"kit": {"members": ["alpha", "beta"], "opt_in": True}})
        self.make_config()
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(["test/skills"], list(self.manifest()["sources"]))
        self.assertEqual((["kit"], {"kit": ["alpha", "beta"]}, ["everyday"]), self.requests())
        self.kept_by_all(
            "Selected 2 items (3 skills):\n  kit (bundle)\n    alpha\n    beta\n  everyday\n",
            ["alpha", "beta", "everyday"],
        )

    def test_a_migration_carries_a_bundle_request_beside_a_skill_preserved_by_a_deployment_that_installed_a_new_one(
        self,
    ) -> None:
        self.make_skill("everyday", "Everyday")
        self.make_skill("newer", "Newer")
        self.pack_from_the_old_source()
        self.rewrite_as_preserved_through_the_upgrade("everyday", "test/old", installed_since=("newer",))
        self.assertEqual(["alpha", "beta"], self.owned("skills", "test/old")["everyday"]["skill_deps"])
        self.make_source_json(bundles={"kit": {"members": ["alpha", "beta"], "opt_in": True}})
        self.make_config()
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(["test/skills"], list(self.manifest()["sources"]))
        self.assertEqual((["kit"], {"kit": ["alpha", "beta"]}, ["everyday", "newer"]), self.requests())
        self.kept_by_all(
            "Selected 3 items (4 skills):\n  kit (bundle)\n    alpha\n    beta\n  everyday\n  newer\n",
            ["alpha", "beta", "everyday", "newer"],
        )

    def test_a_migration_carries_a_bundle_request_beside_a_skill_preserved_by_a_deployment_that_included_a_new_bundle(
        self,
    ) -> None:
        # The source declares no dependency of everyday's, so its filled-in list explains no skill, though no request
        # on its own reaches np, which that deployment installed through a bundle request.
        self.make_skill("everyday", "Everyday")
        self.make_skill("np", "Np")
        pack2 = {"pack2": {"members": ["np"], "opt_in": True}}
        self.pack_from_the_old_source(pack2, include=("pack2",))
        self.rewrite_as_preserved_through_the_upgrade("everyday", "test/old", installed_since=("np",))
        self.assertEqual(["alpha", "beta"], self.owned("skills", "test/old")["everyday"]["skill_deps"])
        self.make_source_json(bundles={"kit": {"members": ["alpha", "beta"], "opt_in": True}, **pack2})
        self.make_config()
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(["test/skills"], list(self.manifest()["sources"]))
        self.assertEqual((["kit", "pack2"], {"kit": ["alpha", "beta"], "pack2": ["np"]}, ["everyday"]), self.requests())
        self.kept_by_all(
            "Selected 3 items (4 skills):\n  kit (bundle)\n    alpha\n    beta\n  pack2 (bundle)\n    np\n  everyday\n",
            ["alpha", "beta", "everyday", "np"],
        )

    def test_a_migration_carries_a_bundle_request_beside_a_preserved_skill_the_deployment_did_not_select(self) -> None:
        self.make_skill("everyday", "Everyday")
        self.make_skill("newer", "Newer")
        self.pack_from_the_old_source()
        self.rewrite_as_preserved_through_the_upgrade(
            "everyday", "test/old", installed_since=("newer",), deselected=True
        )
        self.assertEqual(["newer"], self.manifest()["sources"]["test/old"]["requested_skills"])
        self.make_source_json(bundles={"kit": {"members": ["alpha", "beta"], "opt_in": True}})
        self.make_config()
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual((["kit"], {"kit": ["alpha", "beta"]}, ["everyday", "newer"]), self.requests())
        self.kept_by_all(
            "Selected 3 items (4 skills):\n  kit (bundle)\n    alpha\n    beta\n  everyday\n  newer\n",
            ["alpha", "beta", "everyday", "newer"],
        )

    def test_a_migration_carries_no_request_for_a_member_installed_only_as_a_dependency_beside_a_preserved_skill(
        self,
    ) -> None:
        # everyday's filled-in dependencies name tool, its dependency helper, and more, and tool's list names helper,
        # which the source still declares: helper stays a dependency, and the opt-in bundle hb that holds it stays
        # unrequested.
        self.assert_a_migration_carries_no_request_for_a_dependency_only_member(())

    def test_a_migration_carries_no_request_for_a_member_beside_a_skill_preserved_by_the_deployment_that_installed_it(
        self,
    ) -> None:
        # tool and helper are new, so everyday's filled-in dependencies name only alpha and beta; tool's list names
        # helper, which the source still declares, so hb, which has a member not installed, stays unrequested.
        self.assert_a_migration_carries_no_request_for_a_dependency_only_member(("helper", "tool"))

    def assert_a_migration_carries_no_request_for_a_dependency_only_member(
        self, installed_since: tuple[str, ...]
    ) -> None:
        """Deploy everyday, tool, which depends on helper, a member of the opt-in bundle hb nobody requests, and opt-in
        bundle pack from test/old, rewrite the old entry as preserving everyday in a deployment that also installed the
        skills installed_since names, and migrate: hb stays unrequested and --all keeps what is installed."""
        self.make_skill("everyday", "Everyday")
        self.make_skill("tool", "Tool", skill_deps=["helper"])
        self.make_skill("helper", "Helper")
        self.make_skill("mate", "Mate")
        hb = {"hb": {"members": ["helper", "mate"], "opt_in": True}}
        self.pack_from_the_old_source(hb)
        self.rewrite_as_preserved_through_the_upgrade("everyday", "test/old", installed_since=installed_since)
        self.assertEqual(
            sorted({"alpha", "beta", "helper", "tool"} - set(installed_since)),
            self.owned("skills", "test/old")["everyday"]["skill_deps"],
        )
        self.make_source_json(bundles={"pack": {"members": ["alpha", "beta"], "opt_in": True}, **hb})
        self.make_config()
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual((["pack"], {"pack": ["alpha", "beta"]}, ["everyday", "tool"]), self.requests())
        self.assertRegex(self.deploy("--dry-run", stdin="\n").output, r"(?m)^  \[ \] [0-9]+\. hb \(bundle, opt-in\)$")
        self.kept_by_all(
            "Selected 3 items (5 skills):\n  pack (bundle)\n    alpha\n    beta\n  everyday\n  tool\n"
            "    helper (dependency)\n",
            ["alpha", "beta", "everyday", "helper", "tool"],
        )

    def test_a_migration_carries_a_bundle_request_beside_a_preserved_skill_whose_list_a_new_skills_list_contains(
        self,
    ) -> None:
        # newer's exact list names everyday, alpha, beta, and more, and this source no longer has newer depend on
        # alpha and beta: as for --all, neither list explains them, so kit's request is carried.
        self.make_skill("everyday", "Everyday")
        self.make_skill("helper", "Helper")
        self.make_skill("newer", "Newer", skill_deps=["alpha", "beta", "everyday", "helper"])
        self.pack_from_the_old_source()
        self.rewrite_as_preserved_through_the_upgrade("everyday", "test/old", installed_since=("helper", "newer"))
        self.assertEqual(["alpha", "beta"], self.owned("skills", "test/old")["everyday"]["skill_deps"])
        self.make_source_json(bundles={"kit": {"members": ["alpha", "beta"], "opt_in": True}})
        self.make_skill("newer", "Newer", skill_deps=["helper"])
        self.make_config()
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(["test/skills"], list(self.manifest()["sources"]))
        self.assertEqual((["kit"], {"kit": ["alpha", "beta"]}, ["everyday", "helper", "newer"]), self.requests())
        self.kept_by_all(
            "Selected 4 items (5 skills):\n  kit (bundle)\n    alpha\n    beta\n  everyday\n  helper\n  newer\n",
            ["alpha", "beta", "everyday", "helper", "newer"],
        )

    def test_a_version_7_entry_left_beside_a_migration_keeps_its_bundle_request(self) -> None:
        self.make_skill("gamma", "Gamma")
        old = self.pack_from_a_version_7_entry([])
        self.remove_skill("alpha")
        self.remove_skill("beta")
        self.make_source_json()
        self.make_config()
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(["alpha", "beta"], sorted(self.owned("skills", "test/old")))
        # The migration saved the old entry as version 8 with the dependencies the upgrade filled in.
        self.assertEqual(["beta", "gamma"], self.owned("skills", "test/old")["alpha"]["skill_deps"])
        shutil.rmtree(old / "skills" / "gamma")
        (old / "deploy-meta" / "gamma.json").unlink()
        result = self.deploy_from(old, "--all", "--dry-run")
        self.assertIn("Selected 1 item (2 skills):\n  pack (bundle)\n    alpha\n    beta\n", result.output)
        self.assertEqual({"UNCHANGED": ["alpha", "beta"]}, self.report_groups(result.output, "DRY RUN"))

    def gamma_from_another_source_beside_pack(self) -> None:
        """Deploy gamma from test/old, then opt-in bundle pack [alpha, beta] from this source by request."""
        self.make_source_json("test/old")
        self.make_skill("gamma", "Gamma")
        self.make_config("test/old")
        self.deploy_from(self.snapshot_source("old"), "--all")
        self.remove_skill("gamma")
        self.make_source_json(bundles={"pack": {"members": ["alpha", "beta"], "opt_in": True}})
        self.make_skill("alpha", "Alpha")
        self.make_skill("beta", "Beta")
        self.make_config()
        self.deploy_ok("--all", "--include", "pack")

    def test_a_migration_leaves_the_record_of_a_bundle_it_carries_nothing_into(self) -> None:
        self.gamma_from_another_source_beside_pack()
        self.make_source_json(bundles={"pack": {"members": ["beta"], "opt_in": True}})
        self.make_skill("alpha", "Alpha", opt_in=True)
        self.make_skill("gamma", "Gamma")
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual((["pack"], {"pack": ["alpha", "beta"]}, ["gamma"]), self.requests())
        self.kept_by_all(
            "Selected 3 items (3 skills):\n  pack (bundle)\n    beta\n  alpha\n  gamma\n", ["alpha", "beta", "gamma"]
        )

    def test_a_migration_into_an_entry_recorded_without_members_keeps_what_its_requests_stood_for(self) -> None:
        self.gamma_from_another_source_beside_pack()
        self.drop_bundle_members()
        self.make_source_json(bundles={"kit": {"members": ["beta"], "opt_in": True}})
        self.make_skill("alpha", "Alpha", opt_in=True)
        self.make_skill("gamma", "Gamma")
        self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual((["pack"], {"pack": []}, ["alpha", "beta", "gamma"]), self.requests())
        self.kept_by_all(
            "Selected 3 items (3 skills):\n  kit (bundle)\n    beta\n  alpha\n  gamma\n", ["alpha", "beta", "gamma"]
        )

    def test_migration_transfers_the_skill_and_shared_intersection(self) -> None:
        self.migrates_the_skill_and_shared_intersection({"role": "owner"})

    def test_migration_moves_a_shared_asset_whose_entry_records_no_role_as_the_owner_it_reads_as(self) -> None:
        # The manifest reads a shared entry with no role as its owner's, so migration moves it as an owned asset
        # rather than leave behind an asset the old source still owns.
        self.migrates_the_skill_and_shared_intersection({})

    def migrates_the_skill_and_shared_intersection(self, role: dict[str, str]) -> None:
        self.make_source_json("new/source", shared_assets={"shared-doc.md": "owner"})
        alpha = self.make_skill("alpha", "Alpha content")
        self.make_skill("beta", "Beta content")
        self.make_shared_asset("shared-doc.md", "Shared content")
        self.make_config("new/source")
        shutil.copytree(alpha, self.skills_dir / "alpha")
        self.write(self.skills_dir / "old-only" / "SKILL.md", "old only\n")
        shutil.copy(self.source / "skills" / "shared-doc.md", self.skills_dir / "shared-doc.md")
        self.write_manifest(
            {
                "manifest_version": 6,
                "sources": {
                    "old/source": {
                        "source_dir": "old",
                        "selected_skills": ["alpha", "old-only"],
                        "skills": {
                            "alpha": {"hash": hashing.hash_path(self.skills_dir / "alpha")},
                            "old-only": {"hash": hashing.hash_path(self.skills_dir / "old-only")},
                        },
                        "shared": {
                            "shared-doc.md": {"hash": hashing.hash_path(self.skills_dir / "shared-doc.md"), **role}
                        },
                    }
                },
            }
        )
        result = self.deploy_ok("--migrate-from", "old/source")
        self.assertIn("Moved ownership from 'old/source' to 'new/source'.", result.output)
        self.assertIn(
            "MIGRATED (2):\n  alpha\n  shared-doc.md (shared asset)\n",
            result.output,
        )
        sources = self.manifest()["sources"]
        self.assertIn("alpha", sources["new/source"]["skills"])
        self.assertNotIn("beta", sources["new/source"]["skills"])
        self.assertIn("old-only", sources["old/source"]["skills"])
        self.assertNotIn("selected_skills", sources["new/source"])
        # The entry moves as recorded, and reads as the new source's owned asset.
        self.assertEqual("owner", manifest.shared_role(sources["new/source"]["shared"]["shared-doc.md"]))
        self.assertNotIn("shared-doc.md", sources["old/source"]["shared"])

    def test_migration_hash_mismatch_leaves_the_manifest_unchanged(self) -> None:
        self.make_source_json("new/source")
        alpha = self.make_skill("alpha", "Alpha content")
        self.make_config("new/source")
        shutil.copytree(alpha, self.skills_dir / "alpha")
        self.write_manifest(
            {
                "manifest_version": 6,
                "sources": {
                    "old/source": {
                        "source_dir": "old",
                        "selected_skills": ["alpha"],
                        "skills": {"alpha": {"hash": hashing.hash_path(self.skills_dir / "alpha")}},
                        "shared": {},
                    }
                },
            }
        )
        self.append(self.skills_dir / "alpha" / "SKILL.md", "modified\n")
        before = hashlib.sha256(self.manifest_file.read_bytes()).hexdigest()
        self.deploy_fails("--migrate-from", "old/source", pattern="differs from the old manifest")
        self.assertEqual(before, hashlib.sha256(self.manifest_file.read_bytes()).hexdigest())

    def test_a_name_this_source_deploys_as_another_kind_stays_with_the_old_source_and_the_deployment_refuses(
        self,
    ) -> None:
        self.make_source_json("test/old")
        self.make_skill("alpha", "Old alpha skill")
        self.make_skill("gamma", "Gamma")
        self.make_config("test/old")
        self.deploy_from(self.snapshot_source("old"), "--all")
        self.remove_skill("alpha")
        self.make_source_json(shared_assets={"alpha": "owner"})
        self.make_shared_asset("alpha", "New alpha shared asset")
        self.make_skill("gamma", "Gamma", shared_deps=["alpha"])
        self.make_config()
        before = self.owned("skills", "test/old")["alpha"]
        result = self.deploy_ok("--migrate-from", "test/old")
        self.assertEqual(["gamma"], self.report_groups(result.output, "MIGRATED")["MIGRATED"])
        self.assertEqual(before, self.owned("skills", "test/old")["alpha"])
        self.assertNotIn("alpha", self.owned("skills"))
        self.assertNotIn("alpha", self.owned("shared"))
        refused = self.deploy_fails("--all", pattern="collides with")
        self.assertIn(
            "ERROR: Shared asset 'alpha' collides with a skill owned by source 'test/old'.\n"
            "One name cannot be deployed as two kinds. Rename it in one source, or stop deploying it from "
            "'test/old'.\n",
            refused.output,
        )
        self.assertIn("Old alpha skill", self.skill_text("alpha"))

    def test_migration_argument_rules(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        self.deploy_fails("--migrate-from", code=2, pattern="argument --migrate-from: expected one argument")
        self.deploy_fails("--migrate-from", "Not Valid", code=2, pattern="Invalid migration source ID")
        self.deploy_fails("--migrate-from", "test/skills", code=2, pattern="must name a different source")
        self.deploy_fails(
            "--migrate-from", "old/source", "--dry-run", code=2, pattern="cannot be combined with --dry-run"
        )


class RenameMigrationTests(RecoveryTestCase):
    """A source that renames its skills, recording each old name in source.json's renamed, carries an installation
    under the old names to the new ones on its next deployment."""

    RENAMED: ClassVar[dict[str, str]] = {"cost": "audit", "extra": "extended", "core": "owner-core"}

    def old_layout(self) -> None:
        """Deploy the old names: a skill, an opt-in skill requested on its own, and the hidden core both depend on,
        beside a skill that keeps its name, with a permanent backup of that skill's modified copy in the home."""
        self.make_source_json()
        self.make_skill("alpha", "Alpha", skill_deps=["core"])
        self.make_skill("cost", "Cost", skill_deps=["core"])
        self.make_skill("extra", "Extra", skill_deps=["core"], opt_in=True)
        self.make_skill("core", "Core", selectable=False)
        self.make_config()
        self.deploy_ok("--all", "--include", "extra")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "# local note\n")
        self.deploy_ok("--all", "--force-item", "alpha")

    def rename_in_source(self) -> None:
        for name in self.RENAMED:
            self.remove_skill(name)
        self.make_skill("alpha", "Alpha", skill_deps=["owner-core"])
        self.make_skill("audit", "Audit", skill_deps=["owner-core"])
        self.make_skill("extended", "Extended", skill_deps=["owner-core"], opt_in=True)
        self.make_skill("owner-core", "Owner core", selectable=False)
        self.make_source_json(renamed=self.RENAMED)

    def permanent_backups(self) -> dict[str, str]:
        return {
            path.relative_to(self.skills_dir / ".backups").as_posix(): path.read_text(encoding="utf-8")
            for path in (self.skills_dir / ".backups").rglob("*")
            if path.is_file()
        }

    def test_the_next_deployment_moves_every_old_name_to_its_new_one(self) -> None:
        self.old_layout()
        backups = self.permanent_backups()
        self.assertEqual(1, len(backups), backups)
        self.rename_in_source()
        report = self.report_groups(self.deploy_ok("--all").output, "DEPLOYED")
        self.assertEqual(["audit (from cost)", "extended (from extra)", "owner-core (from core)"], report["RENAMED"])
        self.assertEqual({"RENAMED", "UNCHANGED"}, set(report), report)
        new_names = ["alpha", "audit", "extended", "owner-core"]
        self.assertEqual(new_names, sorted(self.owned("skills")))
        self.assertEqual(["alpha", "audit", "extended"], sorted(self.owned("wrappers")))
        for directory, kind in ((self.skills_dir, "skills"), (self.agents_dir, "wrappers")):
            held = sorted(path.name for path in directory.iterdir() if not path.name.startswith("."))
            self.assertEqual(sorted(self.owned(kind)), held, "every folder in the home is owned")
        self.assertIn("Audit", self.skill_text("audit"))
        self.assertEqual(["owner-core"], self.owned("skills")["alpha"]["skill_deps"])
        # extended is opt-in: --all keeps it, without --include, because the request for extra carried to it.
        self.assertEqual(new_names[:-1], self.manifest()["sources"]["test/skills"]["requested_skills"])
        self.assertEqual(backups, self.permanent_backups(), "the permanent backup is intact")
        self.assertEqual({"UNCHANGED"}, set(self.report_groups(self.deploy_ok("--all").output, "DEPLOYED")))

    def test_the_dry_run_reports_each_move_under_rename(self) -> None:
        self.old_layout()
        self.rename_in_source()
        before = tree_state(self.home)
        report = self.report_groups(self.deploy_ok("--all", "--dry-run").output, "DRY RUN")
        self.assertEqual(["audit (from cost)", "extended (from extra)", "owner-core (from core)"], report["RENAME"])
        self.assertEqual({"RENAME", "UNCHANGED"}, set(report), report)
        self.assertEqual(before, tree_state(self.home))

    def test_a_modified_old_copy_is_preserved_and_named_with_its_new_name(self) -> None:
        self.old_layout()
        self.append(self.skills_dir / "cost" / "SKILL.md", "# local note\n")
        self.rename_in_source()
        report = self.report_groups(self.deploy_ok("--all").output, "DEPLOYED")
        self.assertEqual(["cost (modified since last deploy, renamed 'audit' in the source)"], report["PRESERVED"])
        # The preserved copy still runs on the old core, which stays beside the new one.
        self.assertEqual(["core (needed by cost)"], report["KEPT"])
        self.assertEqual(["audit", "owner-core"], report["INSTALLED"])
        self.assertEqual(["extended (from extra)"], report["RENAMED"])
        self.assertIn("# local note", self.skill_text("cost"))
        self.assertTrue((self.agents_dir / "cost" / "SKILL.md").is_file(), "its adapter stays with it")

    def test_a_failed_rename_rolls_back_to_the_old_names(self) -> None:
        self.old_layout()
        self.rename_in_source()
        manifest = self.manifest()
        real_move = fsops.move

        def failing_move(source: Path, destination: Path) -> None:
            if "staging" in source.parts and destination == self.skills_dir / "owner-core":
                raise OSError("synthetic rename failure")
            real_move(source, destination)

        with mock.patch("deployer.fsops.move", side_effect=failing_move):
            result = self.deploy_fails("--all", pattern="reconciling the current journal", changes_home=RECOVERS)
        self.assertIn("synthetic rename failure", result.output)
        self.assertEqual(manifest, self.manifest())
        for name in self.RENAMED:
            self.assertTrue((self.skills_dir / name / "SKILL.md").is_file())
            self.assertFalse((self.skills_dir / f"{name}.deploying-bak").exists())
        for name in self.RENAMED.values():
            self.assertFalse((self.skills_dir / name).exists())


class ManifestStateTests(RecoveryTestCase):
    """The manifest state the deployer still reads: last_run_id through the validated loader, and no selected_skills."""

    def test_recovery_reads_the_committed_run_only_from_a_valid_manifest(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        original = hashing.hash_path(self.skills_dir / "alpha")
        (self.skills_dir / "alpha").rename(self.skills_dir / "alpha.deploying-bak")
        self.write_journal("20260101-000000-fake", backup_entry("alpha", original))
        data = self.manifest()
        data["sources"]["test/skills"]["skills"]["alpha"]["hash"] = "not-a-hash"
        self.write_manifest(data)
        # A deployment refuses this manifest before recovery, so recovery is called as the next run would call it.
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            recovered = journal.recover_incomplete(self.paths)
        self.assertFalse(recovered, captured.getvalue())
        self.assert_refusal(
            captured.getvalue(),
            MANIFEST_UNDECIDED.format(run_id="20260101-000000-fake"),
            *undecided_steps(self.staging_run("20260101-000000-fake")),
        )
        self.assertTrue((self.skills_dir / "alpha.deploying-bak").is_dir(), "an unreadable manifest decides nothing")
        self.assertTrue((self.staging_run("20260101-000000-fake") / "journal.jsonl").is_file())

    def test_recovery_stops_at_a_run_whose_manifest_is_missing_and_rolls_nothing_back(self) -> None:
        # A run saves the manifest before its journal, so a journal beside no manifest means the manifest was moved
        # or lost: the run may have been committed, so recovery keeps it, as it does beside an unreadable manifest.
        self.deployed(("alpha", "Alpha content"))
        self.write(self.skills_dir / "alpha.deploying-bak" / "SKILL.md", "previous alpha\n")
        backup_hash = hashing.hash_path(self.skills_dir / "alpha.deploying-bak")
        installed = hashing.hash_path(self.skills_dir / "alpha")
        self.commit("20260101-000000-kept")
        self.write_journal(
            "20260101-000000-kept",
            backup_entry("alpha", backup_hash, False, "20260101-000000-kept"),
            install_entry("alpha", installed),
        )
        self.manifest_file.rename(self.root / "moved-manifest.json")
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            recovered = journal.recover_incomplete(self.paths)
        self.assertFalse(recovered, captured.getvalue())
        self.assert_refusal(
            captured.getvalue(),
            MANIFEST_UNDECIDED.format(run_id="20260101-000000-kept"),
            *undecided_steps(self.staging_run("20260101-000000-kept")),
        )
        self.assertNotIn("rolling back", captured.getvalue())
        self.assertEqual(installed, hashing.hash_path(self.skills_dir / "alpha"))
        self.assertTrue((self.skills_dir / "alpha.deploying-bak").is_dir())
        self.assertEqual(
            [journal.PendingRun("20260101-000000-kept", recoverable=False)], journal.pending_runs(self.paths)
        )
        self.assertIsNone(journal.journaled_runs(self.paths))

    def test_a_failure_beside_a_missing_manifest_gives_manual_steps_that_decide_no_commit(self) -> None:
        # The journal's stat fails before the run reads the manifest, so recover_incomplete prints the manual steps:
        # beside no manifest they say the run's state cannot be told, never that it was not committed.
        self.deployed(("alpha", "Alpha content"))
        run = "20260101-000000-held"
        journal_file = self.write_journal(run, install_entry("alpha", ZERO_HASH))
        self.manifest_file.unlink()
        real_is_occupied = file_presence.is_occupied

        def unreadable_journal(path: Path, *rest: Any) -> bool:
            if path == journal_file:
                raise PermissionError(13, "Access is denied", str(path))
            return bool(real_is_occupied(path, *rest))

        captured = io.StringIO()
        with (
            mock.patch("deployer.journal.file_presence.is_occupied", side_effect=unreadable_journal),
            contextlib.redirect_stdout(captured),
            contextlib.redirect_stderr(captured),
        ):
            recovered = journal.recover_incomplete(self.paths)
        self.assertFalse(recovered, captured.getvalue())
        self.assert_refusal(
            captured.getvalue(),
            f"  ERROR: Recovery of run {run} failed at {forward(journal_file)}: Access is denied",
            *undecided_steps(journal_file.parent),
        )
        self.assertNotIn("was not committed", captured.getvalue())

    def test_a_committed_run_whose_manifest_was_moved_aside_is_refused_alike_and_never_rolled_back(self) -> None:
        # A run killed after its commit, then the manifest moved out of the skills folder, as "A state file that does
        # not read" suggests for a manifest the user does not trust: recovery once read that as no run committed.
        self.deployed(("alpha", "Alpha content"))
        run = "20260101-000000-kept"
        self.write(self.skills_dir / "alpha.deploying-bak" / "SKILL.md", "previous alpha\n")
        backup_hash = hashing.hash_path(self.skills_dir / "alpha.deploying-bak")
        installed = hashing.hash_path(self.skills_dir / "alpha")
        self.commit(run)
        self.write_journal(run, backup_entry("alpha", backup_hash, False, run), install_entry("alpha", installed))
        moved = self.root / "moved-manifest.json"
        self.manifest_file.rename(moved)
        refusal = [
            f"ERROR: The manifest {forward(self.manifest_file)} is missing, but run {run}'s journal remains, so "
            "whether that run was committed cannot be told.",
            "Put back the manifest you moved, if you did. Otherwise reconcile the run by hand, then rerun with "
            "--dry-run: a run an earlier release left unfinished on a first deployment was not committed.",
            SEE_RECOVERY_FAILED,
        ]
        for arguments in (("--all", "--dry-run"), ("--all",)):
            with self.subTest(arguments=arguments):
                result = self.deploy_fails(*arguments, pattern="is missing, but run")
                printed = result.output.splitlines()
                at = printed.index(refusal[0])
                self.assertEqual(refusal, printed[at : at + len(refusal)], result.output)
                self.assertNotIn("Recovering", result.output)
                self.assertNotIn("Pending recovery", result.output)
        # The manifest put back decides: the committed run is completed, never rolled back.
        moved.rename(self.manifest_file)
        result = self.deploy_ok("--all")
        self.assertIn(f"Recovering committed run {run} (completing finalization)...", result.output)
        self.assertEqual(installed, hashing.hash_path(self.skills_dir / "alpha"))
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())

    def test_a_run_whose_journal_holds_no_entry_yet_beside_no_manifest_is_refused_too(self) -> None:
        # Beside a manifest such a run is only deleted; beside none, whether it was committed cannot be told either.
        self.deployed(("alpha", "Alpha content"))
        run = "20260101-000000-unwritten"
        self.write(self.staging_run(run) / "journal.jsonl", "")
        self.manifest_file.rename(self.root / "moved-manifest.json")
        result = self.deploy_fails("--all", "--dry-run", pattern="is missing, but run")
        self.assert_refusal(
            result.output,
            f"ERROR: The manifest {forward(self.manifest_file)} is missing, but run {run}'s journal remains, so "
            "whether that run was committed cannot be told.",
            "Put back the manifest you moved, if you did. Otherwise reconcile the run by hand, then rerun with "
            "--dry-run: a run an earlier release left unfinished on a first deployment was not committed.",
            SEE_RECOVERY_FAILED,
        )

    def test_a_first_deployment_saves_the_empty_manifest_before_its_journal_and_a_kill_then_rolls_back(self) -> None:
        # A first deployment journals beside a manifest too, so a run killed before its commit is told from one whose
        # manifest was moved: the next deployment rolls it back, as it does any run the manifest does not record.
        self.make_source_json()
        self.make_skill("alpha", "Alpha content")
        self.make_config()
        real_carry_out = plan.carry_out
        manifests: list[dict[str, Any]] = []

        def killed_after_the_first_change(*arguments: Any) -> None:
            manifests.append(json.loads(self.manifest_file.read_text(encoding="utf-8")))
            real_carry_out(*arguments)
            raise Killed

        with (
            mock.patch("deployer.plan.carry_out", side_effect=killed_after_the_first_change),
            self.assertRaises(Killed),
        ):
            self.deploy("--all", changes_home=FAILS_PARTWAY)
        # The manifest stood, empty, before the journal recorded the first change.
        self.assertEqual([{"manifest_version": manifest.MANIFEST_VERSION, "sources": {}}], manifests)
        self.assertEqual([True], [run.recoverable for run in journal.pending_runs(self.paths)])
        result = self.deploy_ok("--all")
        self.assert_lines(result.output, "  Recovery complete.")
        self.assertRegex(result.output, r"Recovering uncommitted run \S+ \(rolling back\)\.\.\.")
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertEqual([], journal.pending_runs(self.paths))

    def test_a_manifest_with_the_old_selected_skills_key_loads_and_loses_it_on_commit(self) -> None:
        self.deployed(("alpha", "Alpha content"))
        data = self.manifest()
        data["sources"]["test/skills"]["selected_skills"] = ["alpha"]
        data["sources"]["other/source"] = {"source_dir": "other", "selected_skills": ["beta"], "skills": {}}
        self.write_manifest(data)
        self.deploy_ok("--all")
        sources = self.manifest()["sources"]
        self.assertNotIn("selected_skills", sources["test/skills"])
        self.assertEqual(["beta"], sources["other/source"]["selected_skills"], "another source's entry is left as is")

    def test_migration_leaves_no_old_source_held_only_by_selected_skills(self) -> None:
        self.make_source_json("new/source")
        alpha = self.make_skill("alpha", "Alpha content")
        self.make_config("new/source")
        shutil.copytree(alpha, self.skills_dir / "alpha")
        self.write_manifest(
            {
                "manifest_version": 7,
                "sources": {
                    "old/source": {
                        "source_dir": "old",
                        "requested_skills": ["alpha"],
                        "selected_skills": ["alpha"],
                        "skills": {"alpha": {"hash": hashing.hash_path(self.skills_dir / "alpha")}},
                    }
                },
            }
        )
        self.deploy_ok("--migrate-from", "old/source")
        sources = self.manifest()["sources"]
        self.assertNotIn("old/source", sources)
        self.assertEqual(["alpha"], sources["new/source"]["requested_skills"])
        self.assertNotIn("selected_skills", sources["new/source"])


def test_each_journal_op_tags_one_entry_shape() -> None:
    assert get_args(journal.Op) == ("backup", "install", "preserve", "delete")
    shapes = (journal.BackupEntry, journal.InstallEntry, journal.PreserveEntry, journal.DeleteEntry)
    assert [get_args(get_type_hints(shape)["op"]) for shape in shapes] == [
        ("backup",),
        ("install",),
        ("preserve",),
        ("delete",),
    ]


class KeptBesideItsItemTests(DeployerTestCase):
    """After the manifest commit nothing refuses: in every root, a copy the run cannot keep under .backups, because its
    folder cannot be made, its move fails, or something is already there, stays beside its item, the run finishes and
    clears its journal, and the next deployment of the item refuses until the user moves the copy. Finalization and
    recovery end the same way."""

    RUN_ID = "20991231-000000-beef"

    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.make_agent("reviewer", "Review the change.")
        self.make_skill("alpha", "Alpha at {{HOME}}", ["HOME"], agent_deps=["reviewer"])
        self.make_config()
        self.deploy_ok("--all")
        self.items = {
            self.skills_dir: self.skills_dir / "alpha",
            self.agents_dir: self.agents_dir / "alpha",
            self.claude_agents_dir: self.claude_agents_dir / "reviewer.md",
        }
        for item in self.items.values():
            self.append(self.content(item), "# edit\n")

    @staticmethod
    def content(item: Path) -> Path:
        return item / "SKILL.md" if item.is_dir() else item

    def frozen_run_id(self) -> contextlib.ExitStack:
        """Give the next deployment RUN_ID, so a test can name its backup folder before it runs."""
        stamp, suffix = self.RUN_ID.rsplit("-", 1)
        real = time.strftime
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch("secrets.token_hex", return_value=suffix))
        stack.enter_context(
            mock.patch(
                "time.strftime", side_effect=lambda form, *rest: stamp if form == "%Y%m%d-%H%M%S" else real(form, *rest)
            )
        )
        return stack

    def steps(self, root: Path, item: Path) -> dict[str, Callable[[], contextlib.AbstractContextManager[object]]]:
        """Each step after the commit that can keep a copy from .backups, as a fault it injects into the run."""
        run_folder = root / ".backups" / self.RUN_ID
        transient = root / transient_name(item.name)
        real_commit = pipeline._commit_manifest

        def commit_then_fill(*arguments: Any) -> None:
            real_commit(*arguments)
            self.write(self.content(run_folder / item.name), "already here\n")

        return {
            "the run folder cannot be made": lambda: failing_at("make_directories", run_folder),
            "the move fails": lambda: failing_at("move", transient),
            "a target is already there": lambda: mock.patch.object(
                pipeline, "_commit_manifest", side_effect=commit_then_fill
            ),
        }

    def interrupted_finalization(self) -> contextlib.AbstractContextManager[object]:
        """Stop the run as finalization begins, so the immediate recovery completes the committed run."""
        return mock.patch.object(pipeline, "_finalize", side_effect=RuntimeError("interrupted after the commit"))

    def assert_kept_beside(self, output: str, root: Path, item: Path) -> None:
        transient = root / transient_name(item.name)
        self.assertIn(f"{item.name}'s previous copy is kept at {forward(transient)}", output)
        self.assertIn("# edit", self.content(transient).read_text(encoding="utf-8"))
        self.assertNotIn("# edit", self.content(item).read_text(encoding="utf-8"))
        staging = self.paths.staging_root
        self.assertEqual([], sorted(staging.rglob("journal.jsonl")) if staging.exists() else [])
        self.assertFalse(self.lock_dir.exists())
        # Every other root kept its copy as usual.
        for other, other_item in self.items.items():
            if other != root:
                kept = self.content(other / ".backups" / self.RUN_ID / other_item.name)
                self.assertIn("# edit", kept.read_text(encoding="utf-8"))
        self.deploy_fails("--all", pattern="transient backup already exists")

    def test_the_warning_gives_the_reason_the_copy_could_not_be_moved(self) -> None:
        transient = self.skills_dir / transient_name("alpha")
        start = self.root / "home-before-each-reason"
        shutil.copytree(self.home, start, symlinks=True)
        real_move = fsops.move
        # An OSError is named by its own message where it has one, and by its whole text where it has none.
        for error, reason in (
            (denied(transient), "Access is denied"),
            (OSError("synthetic move failure"), "synthetic move failure"),
        ):
            with self.subTest(reason=reason):

                def failing_move(source: Path, destination: Path, error: OSError = error) -> None:
                    if source == transient:
                        raise error
                    real_move(source, destination)

                with self.frozen_run_id(), mock.patch("deployer.fsops.move", side_effect=failing_move):
                    result = self.deploy_ok("--all", "--force")
                self.assertIn(
                    f"since it could not be moved to .backups/{self.RUN_ID}/alpha: {reason}. Move it out of the root",
                    result.output,
                )
            self.reset(start)

    def test_each_step_after_the_commit_keeps_the_copy_beside_its_item_in_finalization_and_in_recovery(self) -> None:
        start = self.root / "home-before-each-row"
        shutil.copytree(self.home, start, symlinks=True)
        for root, item in self.items.items():
            for step, fault in self.steps(root, item).items():
                for path in ("finalization", "recovery"):
                    with self.subTest(root=root.relative_to(self.home).as_posix(), step=step, path=path):
                        with self.frozen_run_id(), fault():
                            if path == "finalization":
                                result = self.deploy_ok("--all", "--force")
                            else:
                                with self.interrupted_finalization():
                                    result = self.deploy_fails(
                                        "--all", "--force", pattern="Recovery complete.", changes_home=FAILS_PARTWAY
                                    )
                        self.assert_kept_beside(result.output, root, item)
                    self.reset(start)

    def reset(self, start: Path) -> None:
        """Put the home back as setUp left it, each item edited and no run under way."""
        shutil.rmtree(self.home)
        shutil.copytree(start, self.home, symlinks=True)


class BackupProbeTests(DeployerTestCase):
    """The deployment proves, before its first change, that it can make a folder and a file under each root's
    .backups, and a refused run leaves the home as it found it, a .backups the probe made included."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.make_agent("reviewer", "Review the change.")
        self.make_skill("alpha", "Alpha at {{HOME}}", ["HOME"], agent_deps=["reviewer"])
        self.make_config()
        self.deploy_ok("--all")
        self.append(self.claude_agents_dir / "reviewer.md", "# edit\n")

    def test_a_backups_folder_that_takes_folders_but_no_files_is_refused_before_the_first_change(self) -> None:
        backups = self.claude_agents_dir / ".backups"
        backups.mkdir()
        real = fsops.write_file

        def refuse_files(path: Path, content: bytes) -> None:
            if backups in path.parents:
                raise denied(path)
            real(path, content)

        with mock.patch("deployer.fsops.write_file", side_effect=refuse_files):
            self.deploy_fails("--all", "--force-item", "reviewer", pattern="Backup path is not writable")

    def test_a_probe_whose_cleanup_fails_lets_the_deployment_go_on(self) -> None:
        # What the probe made is removed when it can be; a removal that fails changes nothing the run relies on, so the
        # deployment goes on and keeps its copy in the folder the probe already made.
        run_folder = self.claude_agents_dir / ".backups"
        real_remove = fsops.remove
        state = {"failed": False}

        def failing_remove(path: Path) -> None:
            if path.parent == run_folder and not state["failed"]:
                state["failed"] = True
                raise denied(path)
            real_remove(path)

        with mock.patch("deployer.fsops.remove", side_effect=failing_remove):
            self.deploy_ok("--all", "--force-item", "reviewer")
        self.assertTrue(state["failed"])
        [kept] = list(run_folder.glob("*/reviewer.md"))
        self.assertIn("# edit", kept.read_text(encoding="utf-8"))

    def test_a_refused_probe_removes_the_backups_folder_it_made(self) -> None:
        backups = self.skills_dir / ".backups"
        real = fsops.make_directories

        def make_backups_then_refuse(path: Path) -> None:
            if backups in path.parents:
                real(backups)
                raise denied(path)
            real(path)

        with mock.patch("deployer.fsops.make_directories", side_effect=make_backups_then_refuse):
            self.deploy_fails("--all", "--force-item", "reviewer", pattern="Backup path is not writable")
        self.assertFalse(os.path.lexists(backups))


# The second every run in RunIdTests starts in, so two runs can draw the same ID.
RUN_START = "20261115-190503"
RUN_START_TIME = time.struct_time((2026, 11, 15, 19, 5, 3, 6, 319, 0))


@contextlib.contextmanager
def drawn_run_tokens(*tokens: str) -> Iterator[list[str]]:
    """Start every run in RUN_START's second and have it draw tokens in order, through the clock and the random source
    journal.new_run_id reads; any other token the journal draws stays random. Yields the tokens not yet drawn."""
    pending = list(tokens)

    def token_hex(nbytes: int) -> str:
        return pending.pop(0) if nbytes == 2 else secrets.token_hex(nbytes)

    clock = types.SimpleNamespace(strftime=time.strftime, gmtime=lambda: RUN_START_TIME)
    with (
        mock.patch.object(journal, "secrets", types.SimpleNamespace(token_hex=token_hex)),
        mock.patch.object(journal, "time", clock),
    ):
        yield pending


class RunIdTests(RecoveryTestCase):
    def test_a_failed_run_that_draws_the_committed_run_id_draws_again_and_is_rolled_back(self) -> None:
        # Recovery reads a run whose ID is the manifest's last_run_id as committed, so a failed run that kept the
        # committed run's ID would be completed rather than rolled back.
        with drawn_run_tokens("5d3d") as pending:
            self.deployed(("alpha", "Original alpha"), ("obsolete", "Original obsolete"))
        self.assertEqual([], pending)
        self.assertEqual(f"{RUN_START}-5d3d", self.manifest()["last_run_id"])
        self.remove_skill("obsolete")
        self.make_skill("alpha", "Updated alpha")
        real_move = fsops.move

        def failing_move(source: Path, destination: Path) -> None:
            if "staging" in source.parts and source.name == "alpha" and destination == self.skills_dir / "alpha":
                raise OSError("synthetic install move failure")
            real_move(source, destination)

        with mock.patch("deployer.fsops.move", side_effect=failing_move), drawn_run_tokens("5d3d", "0b0b") as pending:
            # deploy_fails holds the home unchanged: the run is rolled back, leaving no .deploying-bak copy, staging
            # folder, or lock.
            result = self.deploy_fails("--all", pattern="reconciling the current journal")
        self.assertEqual([], pending)
        self.assertIn(f"Recovering uncommitted run {RUN_START}-0b0b (rolling back)...", result.output)
        self.assertNotIn("Recovering committed run", result.output)
        self.assertEqual(f"{RUN_START}-5d3d", self.manifest()["last_run_id"])

    def test_a_run_draws_again_over_a_kept_backup_folder_an_earlier_run_left(self) -> None:
        self.deployed(("alpha", "Alpha"))
        # Each run's own token differs from the last, which the manifest records as committed.
        for root, token in ((self.skills_dir, "0b01"), (self.agents_dir, "0b02"), (self.claude_agents_dir, "0b03")):
            with self.subTest(root=root.name):
                left = root / ".backups" / f"{RUN_START}-5d3d"
                left.mkdir(parents=True)
                with drawn_run_tokens("5d3d", token) as pending:
                    result = self.deploy_ok("--all")
                self.assertEqual([], pending)
                self.assertIn(f"Run ID: {RUN_START}-{token}", result.output)
                self.assertTrue(left.is_dir())
                left.rmdir()

    def test_a_run_draws_again_over_a_staging_folder_recovery_could_not_delete(self) -> None:
        self.deployed(("alpha", "Alpha"))
        left = self.staging_run(f"{RUN_START}-5d3d")
        with failing_at("remove", left), drawn_run_tokens("5d3d", "0b0b") as pending:
            result = self.deploy_ok("--all")
        self.assertEqual([], pending)
        self.assertIn("It holds no journal, so the next deployment deletes it.", result.output)
        self.assertIn(f"Run ID: {RUN_START}-0b0b", result.output)

    def test_a_folder_the_draw_cannot_stat_fails_the_run_before_it_writes_anything(self) -> None:
        self.deployed(("alpha", "Alpha"))
        unreadable = self.skills_dir / ".backups" / f"{RUN_START}-5d3d"
        real = file_presence.is_occupied

        def is_occupied(path: Path) -> bool:
            if path == unreadable:
                raise denied(path)
            return real(path)

        with mock.patch.object(file_presence, "is_occupied", side_effect=is_occupied), drawn_run_tokens("5d3d"):
            # deploy_fails holds the home unchanged.
            result = self.deploy_fails("--all", pattern="Access is denied")
        self.assertIn(forward(unreadable), result.output)
        # The draw fails the run, before it renders, rather than the check of its backup folder before the first write.
        self.assertNotIn("Rendered and validated.", result.output)
