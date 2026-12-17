"""Recovery never removes an empty folder as a reservation fsops.move made.

fsops.move's fallback on macOS and Linux makes an empty folder at a folder's destination before its rename, and a kill
between the two leaves it. Recovery cannot tell that folder from a copy or from another program's empty folder at the
same place, so it removes neither: it stops naming both, as it did before reservations, and the user removes the empty
one. Each case below is a state recovery once took for a reservation, held to what it does without one; each
deployment is also held to the dry run's preview of its recovery (RecoveryTestCase).
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest
from harness import RECOVERS, backup_entry, forward, install_entry
from test_recovery_migration import RecoveryTestCase

from deployer import hashing, journal
from deployer.recovery_io import PreviewIO

RUN = "20260101-000000-look"


class ReservationLookalikeTests(RecoveryTestCase):
    def empty_hash(self) -> str:
        empty = self.root / "empty-for-hash"
        empty.mkdir()
        try:
            return hashing.hash_path(empty)
        finally:
            empty.rmdir()

    def staged(self, item: str, text: str) -> str:
        copy = self.staging_run(RUN) / item
        self.write(copy / "SKILL.md", text)
        return hashing.hash_path(copy)

    def emptied_aside(self, item: str) -> None:
        """Move the deployed item aside as a run does, after the user emptied it."""
        folder = self.skills_dir / item
        for child in folder.iterdir():
            child.unlink()
        folder.rename(self.skills_dir / f"{item}.deploying-bak")

    def test_an_empty_original_a_rollback_restored_is_kept_when_the_run_is_recovered_again(self) -> None:
        """The run replaced alpha, an empty folder, and was killed before installing alpha's copy, which stays staged.
        The first recovery restores the empty original but keeps the journal, since beta's installed copy holds a
        .pyc; once the user removes it, the next recovery meets the restored original beside the staged copy and keeps
        it as the original."""
        self.deployed(("alpha", "Alpha content"), ("beta", "Beta content"))
        alpha, beta = self.skills_dir / "alpha", self.skills_dir / "beta"
        self.emptied_aside("alpha")
        alpha_staged = self.staged("alpha", "alpha from the interrupted run\n")
        beta_original = hashing.hash_path(beta)
        beta.rename(self.skills_dir / "beta.deploying-bak")
        self.write(beta / "SKILL.md", "beta from the interrupted run\n")
        beta_installed = hashing.hash_path(beta)
        pyc = beta / "__pycache__" / "x.cpython-315.pyc"
        pyc.parent.mkdir()
        pyc.write_bytes(b"\0")
        self.write_journal(
            RUN,
            backup_entry("alpha", self.empty_hash(), True, RUN),
            install_entry("alpha", alpha_staged),
            backup_entry("beta", beta_original),
            install_entry("beta", beta_installed),
        )
        first = self.deploy("--all", changes_home=RECOVERS)
        self.assertEqual(1, first.code)
        self.assertEqual([], list(alpha.iterdir()))
        pyc.unlink()
        pyc.parent.rmdir()
        second = self.deploy("--all", changes_home=RECOVERS)
        self.assertEqual(0, second.code, second.output)
        self.assertNotIn("missing", second.output)
        self.assertTrue(alpha.is_dir())
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertFalse((self.home / ".claude" / "deployer" / "staging" / RUN).exists())

    def test_an_empty_original_beside_the_run_s_installed_copy_is_kept_and_named(self) -> None:
        """The run replaced alpha, an empty folder, installed its copy, and was killed; a .pyc in the installed copy
        keeps the rollback from removing it, so the empty original meets it."""
        self.deployed(("alpha", "Alpha content"))
        alpha = self.skills_dir / "alpha"
        self.emptied_aside("alpha")
        original = self.skills_dir / "alpha.deploying-bak"
        inode = original.stat().st_ino
        self.write(alpha / "SKILL.md", "alpha from the interrupted run\n")
        installed = hashing.hash_path(alpha)
        pyc = alpha / "__pycache__" / "x.cpython-315.pyc"
        pyc.parent.mkdir()
        pyc.write_bytes(b"\0")
        self.write_journal(RUN, backup_entry("alpha", self.empty_hash(), True, RUN), install_entry("alpha", installed))
        result = self.deploy("--all", changes_home=RECOVERS)
        self.assertEqual(1, result.code)
        self.assertIn("  WARNING: Both alpha and alpha.deploying-bak exist during rollback", result.output.splitlines())
        self.assertEqual(inode, original.stat().st_ino)
        self.assertEqual([], list(original.iterdir()))

    def test_an_empty_folder_at_a_file_item_s_path_is_kept_and_named(self) -> None:
        """The run moved an agent, a file, aside and was killed; an empty folder stands at the agent's path. fsops.move
        never reserves for a file."""
        agents = self.claude_agents_dir
        agents.mkdir(parents=True, exist_ok=True)
        self.deployed(("alpha", "Alpha content"))
        transient = agents / "reviewer.md.deploying-bak"
        self.write(transient, "the user's agent\n")
        (agents / "reviewer.md").mkdir()
        self.write_journal(RUN, backup_entry("reviewer.md", hashing.hash_path(transient), root="claude-agents"))
        result = self.deploy("--all", changes_home=RECOVERS)
        self.assertEqual(1, result.code)
        warning = "  WARNING: Both reviewer.md and reviewer.md.deploying-bak exist during rollback"
        self.assertIn(warning, result.output.splitlines())
        self.assertTrue((agents / "reviewer.md").is_dir())
        self.assertEqual("the user's agent\n", transient.read_text(encoding="utf-8"))

    @pytest.mark.skipif(sys.platform == "win32", reason="a link to nothing needs no privilege only off Windows")
    def test_an_empty_folder_beside_a_link_at_the_backup_name_is_kept_and_named(self) -> None:
        """A link to nothing stands at alpha's backup name, which fsops.move never reserves for, beside an empty
        folder at alpha's path."""
        self.deployed(("alpha", "Alpha content"))
        alpha = self.skills_dir / "alpha"
        original = hashing.hash_path(alpha)
        alpha.rename(self.root / "elsewhere")
        alpha.mkdir()
        link = self.skills_dir / "alpha.deploying-bak"
        link.symlink_to(self.root / "nowhere")
        self.write_journal(RUN, backup_entry("alpha", original))
        result = self.deploy("--all", changes_home=RECOVERS)
        self.assertEqual(1, result.code)
        self.assertIn("  WARNING: Both alpha and alpha.deploying-bak exist during rollback", result.output.splitlines())
        self.assertTrue(alpha.is_dir())
        self.assertTrue(link.is_symlink())

    def test_another_program_s_empty_folder_at_a_removed_item_s_path_is_kept_and_named(self) -> None:
        """The run moved alpha aside to remove it and was killed; another program then made an empty folder named
        alpha, as an editor reopening the skill does. At the item's own path that folder and a reservation are the same
        state, so recovery keeps both."""
        self.deployed(("alpha", "Alpha content"))
        alpha = self.skills_dir / "alpha"
        original = hashing.hash_path(alpha)
        alpha.rename(self.skills_dir / "alpha.deploying-bak")
        alpha.mkdir()
        inode = alpha.stat().st_ino
        self.write_journal(RUN, backup_entry("alpha", original))
        result = self.deploy("--all", changes_home=RECOVERS)
        self.assertEqual(1, result.code)
        self.assertIn("  WARNING: Both alpha and alpha.deploying-bak exist during rollback", result.output.splitlines())
        self.assertEqual(inode, alpha.stat().st_ino)
        self.assertEqual([], list(alpha.iterdir()))
        self.assertEqual(original, hashing.hash_path(self.skills_dir / "alpha.deploying-bak"))

    def test_a_committed_run_s_empty_kept_copy_is_kept_when_something_stands_at_the_backup_name(self) -> None:
        """A committed run kept alpha's previous copy, an empty folder, under .backups and was killed before clearing
        its journal; something else stands at alpha's backup name when recovery finishes the run."""
        self.deployed(("alpha", "Alpha content"))
        installed = hashing.hash_path(self.skills_dir / "alpha")
        kept = self.skills_dir / ".backups" / RUN / "alpha"
        kept.mkdir(parents=True)
        inode = kept.stat().st_ino
        transient = self.skills_dir / "alpha.deploying-bak"
        self.write(transient / "SKILL.md", "something else\n")
        self.commit(RUN)
        self.write_journal(RUN, backup_entry("alpha", self.empty_hash(), True, RUN), install_entry("alpha", installed))
        result = self.deploy("--all", changes_home=RECOVERS)
        self.assertEqual(1, result.code)
        self.assertIn(
            f"  WARNING: alpha's previous copy is kept at {forward(transient)}, since it could not be moved to "
            f".backups/{RUN}/alpha: Something is already at {forward(kept)}. Move it out of the root after checking "
            'it. See "Backups" in docs/recovery.md.',
            result.output.splitlines(),
        )
        self.assertEqual(inode, kept.stat().st_ino)
        self.assertEqual([], list(kept.iterdir()))
        self.assertEqual("something else\n", (transient / "SKILL.md").read_text(encoding="utf-8"))

    def committed_beside_an_empty_checking_name(self, edited: bool) -> Path:
        """A committed run killed as it reserved alpha's checking name, to judge its displaced copy there: the copy
        stays beside its item, unchanged or, with edited, changed by the user after the kill."""
        self.deployed(("alpha", "Alpha content"))
        transient = self.skills_dir / "alpha.deploying-bak"
        self.write(transient / "SKILL.md", "previous alpha\n")
        backup_hash = hashing.hash_path(transient)
        installed = hashing.hash_path(self.skills_dir / "alpha")
        self.commit(RUN)
        (self.skills_dir / ".alpha.deploying-chk").mkdir()
        if edited:
            self.write(transient / "SKILL.md", "previous alpha, edited after the kill\n")
        self.write_journal(RUN, backup_entry("alpha", backup_hash), install_entry("alpha", installed))
        return transient

    def preview_says(self) -> list[str]:
        """The progress lines the dry run's preview of recovery would print, which it otherwise drops."""
        said: list[str] = []
        with mock.patch.object(PreviewIO, "say", lambda _io, line: said.append(line)):
            journal.pending_runs(self.paths)
        return said

    def test_an_empty_folder_moved_from_the_checking_name_is_never_called_a_preserved_backup(self) -> None:
        """Recovery moves the empty folder at alpha's checking name under .backups and deletes the copy beside the
        item, unchanged and not kept, as the run decided: it says an empty folder was left there, never that a backup
        was preserved, and the preview says the same."""
        self.committed_beside_an_empty_checking_name(edited=False)
        self.assertEqual([], [line for line in self.preview_says() if "Preserved backup" in line])
        result = self.deploy("--all", changes_home=RECOVERS)
        self.assertEqual(0, result.code, result.output)
        self.assertNotIn("Preserved backup", result.output)
        lines = result.output.splitlines()
        self.assertEqual(
            1, sum(line.startswith(f"  WARNING: An empty folder was left at .backups/{RUN}/alpha") for line in lines)
        )
        self.assertEqual([], list((self.skills_dir / ".backups" / RUN / "alpha").iterdir()))

    def test_an_edited_copy_beside_its_item_is_named_and_never_said_to_be_preserved_elsewhere(self) -> None:
        """The user edited alpha's displaced copy after the kill, so recovery keeps it; it cannot go under .backups,
        where the empty folder from the checking name now stands, so it stays beside its item, as a warning says, and
        nothing says a backup was preserved under .backups, which would lead a user to delete the only edited copy."""
        transient = self.committed_beside_an_empty_checking_name(edited=True)
        self.assertEqual([], [line for line in self.preview_says() if "Preserved backup" in line])
        result = self.deploy("--all", changes_home=RECOVERS)
        self.assertNotIn("Preserved backup", result.output)
        self.assertIn(f"  WARNING: alpha's previous copy is kept at {forward(transient)}", result.output)
        self.assertEqual(
            "previous alpha, edited after the kill\n", (transient / "SKILL.md").read_text(encoding="utf-8")
        )
