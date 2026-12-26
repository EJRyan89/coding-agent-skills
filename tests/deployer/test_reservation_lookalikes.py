"""Recovery never removes an empty folder as a reservation fsops.move made.

fsops.move's fallback on macOS and Linux makes an empty folder at a folder's destination before its rename, and a kill
between the two leaves it. Recovery cannot tell that folder from a copy or from another program's empty folder at the
same place, so it removes neither: it stops naming both, as it did before reservations, and the user removes the empty
one. Each case below is a state recovery once took for a reservation, held to what it does without one; each
deployment is also held to the dry run's preview of its recovery (RecoveryTestCase).
"""

from __future__ import annotations

import contextlib
import errno
import os
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import ctypes_bindings
import pytest
from harness import RECOVERS, backup_entry, forward, install_entry
from test_permission_denial import makes_file_links
from test_recovery_migration import RecoveryTestCase

from deployer import hashing, journal, platform_support
from deployer.errors import DeployError
from deployer.recovery_io import PreviewIO

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = pytest.mark.skipif(not makes_file_links(), reason="Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

RUN = "20260101-000000-look"
# How Windows' own rename words its refusal of an existing destination, injected so a test reads it on every platform.
WINDOWS_REFUSAL = "Cannot create a file when that file already exists"


@contextlib.contextmanager
def renaming_as_windows_does() -> Iterator[None]:
    """Moves as on Windows: no no-replace rename and no check before the rename, whose own refusal of an existing
    destination is worded in the platform's own words, not the C library's."""
    real_rename = Path.rename

    def rename(path: Path, target: Path) -> Path:
        if os.path.lexists(target):
            raise FileExistsError(errno.EEXIST, WINDOWS_REFUSAL, os.fspath(path), None, os.fspath(target))
        return real_rename(path, target)

    with (
        mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("none here")),
        mock.patch.object(platform_support, "RENAME_REPLACES", False),
        mock.patch.object(Path, "rename", rename),
    ):
        yield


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

    @LINKABLE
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

    def committed_with(self, transient_holds: str, checking_holds: str) -> tuple[Path, Path]:
        """A committed run of alpha whose displaced copy was changed after the plan read it. transient_holds and
        checking_holds say what stands at its transient and checking names: "" for nothing, "empty" for a folder holding
        no file, "pyc" for one holding only a .pyc the hash leaves out, and "copy" for one holding a file."""
        self.deployed(("alpha", "Alpha content"))
        transient, checking = self.skills_dir / "alpha.deploying-bak", self.skills_dir / ".alpha.deploying-chk"
        self.write(transient / "SKILL.md", "previous alpha\n")
        backup_hash = hashing.hash_path(transient)
        installed = hashing.hash_path(self.skills_dir / "alpha")
        self.commit(RUN)
        (transient / "SKILL.md").unlink()
        transient.rmdir()
        for path, holds in ((transient, transient_holds), (checking, checking_holds)):
            if holds:
                path.mkdir()
            if holds == "pyc":
                self.write(path / "__pycache__" / "x.cpython-315.pyc", "compiled\n")
            elif holds == "copy":
                self.write(path / "SKILL.md", "previous alpha, edited\n")
        self.write_journal(RUN, backup_entry("alpha", backup_hash), install_entry("alpha", installed))
        return transient, checking

    def recovered_warnings(self, unhashable: Path | None = None) -> tuple[list[str], list[str]]:
        """The warnings the dry run's preview gives for the run and those its recovery prints, with hashing refusing
        unhashable, should it be given."""
        real = hashing.hash_path

        def hash_path(path: Path) -> str:
            if path == unhashable:
                raise DeployError("ERROR: Cannot hash it")
            return real(path)

        with mock.patch.object(hashing, "hash_path", side_effect=hash_path):
            [pending] = [pending for pending in journal.pending_runs(self.paths) if pending.run_id == RUN]
            result = self.deploy("--all", changes_home=RECOVERS)
        foreseen = [line for line in pending.lines if line.startswith("  WARNING: ")]
        printed = [line for line in result.output.splitlines() if line.startswith("  WARNING: ")]
        return foreseen, printed

    def assert_named_as_a_copy(self, foreseen: list[str], printed: list[str], start: str) -> None:
        """One warning that starts with start, in the preview and in recovery alike, and none of an empty folder."""
        for lines in (foreseen, printed):
            self.assertEqual(1, sum(line.startswith(f"  WARNING: {start}") for line in lines), lines)
            self.assertFalse(any("An empty folder was left at" in line for line in lines), lines)

    def named_as_a_copy(self, at: str, holds: str) -> None:
        """Recovery of a run whose copy at `at`, its transient or its checking name, is a folder holding as `holds` says
        and cannot be moved on: under .backups, where a folder stands, or back beside its item, where a copy stands.
        With holds "unhashable", the folder holds no file but hashing it fails. The one warning about it names it a
        copy kept, in the preview and in recovery alike, never an empty folder to remove."""
        content = "empty" if holds == "unhashable" else holds
        if at == "transient":
            transient, _ = self.committed_with(content, "")
            (self.skills_dir / ".backups" / RUN / "alpha").mkdir(parents=True)
            start, unhashable = "alpha's previous copy is kept at ", transient
        else:
            _, checking = self.committed_with("copy", content)
            start = "A copy of alpha the deployer was checking before deleting it could not go back beside it"
            unhashable = checking
        foreseen, printed = self.recovered_warnings(unhashable if holds == "unhashable" else None)
        self.assert_named_as_a_copy(foreseen, printed, start)
        self.assertEqual(foreseen, printed)

    # A folder holding only a .pyc hashes as an empty one, but it is a copy.
    def test_a_copy_holding_only_what_the_hash_leaves_out_that_stays_beside_its_item_is_named_a_copy(self) -> None:
        self.named_as_a_copy("transient", "pyc")

    def test_a_copy_holding_only_what_the_hash_leaves_out_kept_from_its_checking_name_is_named_a_copy(self) -> None:
        self.named_as_a_copy("checking", "pyc")

    # A folder whose hashing fails cannot be told to hold no file, so it is named a copy, as every folder was before.
    def test_a_copy_whose_read_fails_that_stays_beside_its_item_is_named_a_copy(self) -> None:
        self.named_as_a_copy("transient", "unhashable")

    def test_a_copy_whose_read_fails_kept_from_its_checking_name_is_named_a_copy(self) -> None:
        self.named_as_a_copy("checking", "unhashable")

    def previewed_as_windows_recovers(self, checking_holds: str) -> str:
        """Recovery, renaming as Windows does, of a run whose copy at its checking name cannot go back beside its item,
        where a copy stands: RecoveryTestCase.deploy holds each warning the preview recorded to the one recovery
        prints, the reason the move was refused included. Returns what recovery printed."""
        self.committed_with("copy", checking_holds)
        with renaming_as_windows_does():
            result = self.deploy("--all", changes_home=RECOVERS)
        self.assertIn("could not go back beside", result.output)
        return result.output

    def test_a_copy_refused_its_way_back_as_windows_refuses_it_is_previewed_as_recovery_words_it(self) -> None:
        self.previewed_as_windows_recovers("copy")

    def test_an_empty_folder_refused_its_way_back_as_windows_refuses_it_is_previewed_as_recovery_words_it(
        self,
    ) -> None:
        output = self.previewed_as_windows_recovers("empty")
        # The reason is the refusal's own words, those of the check before a rename, never the whole error.
        with (
            mock.patch.object(platform_support, "RENAME_REPLACES", True),
            self.assertRaises(FileExistsError) as check,
        ):
            platform_support.refuse_existing_destination(self.skills_dir)
        self.assertIn(
            f"could not go back beside alpha: {check.exception.strerror}. {journal.EMPTY_FOLDER_LEFT}\n", output
        )
