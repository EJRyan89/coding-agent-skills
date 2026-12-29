"""Recovery of a run a deployer made before it left Finder's `.DS_Store` out of the hash: the copies it installed hold
the file its source did, and its journal's hashes count it. Such a copy is the run's own only while the journaled hash
proves every byte of it, the `.DS_Store` files included; a copy anything was changed in or added to stops recovery."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, override
from unittest import mock

from harness import DeployerTestCase, Result, tree_state
from test_recovery_migration import Killed, RecoveryTestCase

from deployer import fsops, hashing, journal

# The first bytes of a .DS_Store Finder wrote, its alignment word and "Bud1", then more of its store, written out so the
# deployer is held to the bytes Finder writes, not to the constant it uses.
FINDER_BYTES = b"\x00\x00\x00\x01Bud1\x00\x00\x10\x00\x00\x00\x08\x00"
STOPPED = "the interrupted run is not recovered, so its copies, its journal, and the lock stay"


class JournaledDigestsTests(DeployerTestCase):
    """What a deletion may record of a copy holding Finder's file: the file only when the journaled hash counts it."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.copy = self.root / "copy"
        self.write(self.copy / "SKILL.md", "alpha\n")
        self.without = hashing.file_digests(self.copy)
        (self.copy / ".DS_Store").write_bytes(FINDER_BYTES)
        self.counted = {**self.without, ".DS_Store": hashing.file_hash(FINDER_BYTES)}

    def test_finders_file_is_named_when_only_the_hash_counting_it_is_the_journaled_one(self) -> None:
        journaled = hashing.hash_of_digests(self.counted)
        self.assertEqual(self.counted, hashing.journaled_digests(self.copy, journaled))

    def test_finders_file_is_not_named_when_the_hash_leaving_it_out_is_the_journaled_one(self) -> None:
        journaled = hashing.hash_of_digests(self.without)
        self.assertEqual(self.without, hashing.journaled_digests(self.copy, journaled))

    def test_finders_file_is_not_named_when_neither_hash_is_the_journaled_one(self) -> None:
        journaled = hashing.hash_of_digests(self.counted)
        self.write(self.copy / "SKILL.md", "my own edit\n")
        digests = hashing.journaled_digests(self.copy, journaled)
        self.assertEqual({"SKILL.md": hashing.file_hash(b"my own edit\n")}, digests)


class FinderFileRecoveryTests(RecoveryTestCase):
    def skills(self, content: str, *, finder: bool = True) -> None:
        """Skills alpha and beta in the source, each folder holding a `.DS_Store` Finder wrote, or none."""
        for name in ("alpha", "beta"):
            self.make_skill(name, f"{name} {content}")
            self.write(self.source / "skills" / name / "references" / "notes.md", f"{name} notes\n")
            stored = self.source / "skills" / name / ".DS_Store"
            if finder:
                stored.write_bytes(FINDER_BYTES)
            else:
                stored.unlink(missing_ok=True)

    def as_before(self) -> Any:
        """The deployer as it was before it knew Finder's file: every `.DS_Store` is read as the skill's own."""
        return mock.patch("ds_store.is_ds_store", return_value=False)

    def interrupted(self, kill: Any) -> None:
        with self.as_before(), kill, self.assertRaises(SystemExit):
            self.deploy("--all", changes_home="the run is killed")

    def configured(self) -> None:
        self.make_source_json()
        self.make_config()

    def uncommitted(self) -> Path:
        """A first install killed after it installed alpha, as it journaled beta's install; alpha's copy."""
        self.configured()
        self.skills("first")
        self.interrupted(self.killed_while_journaling("install", "beta"))
        return self.skills_dir / "alpha"

    def deployed_before(self, content: str, *, finder: bool = True) -> None:
        self.configured()
        self.skills(content, finder=finder)
        with self.as_before():
            self.deploy_ok("--all")

    def uncommitted_update(self) -> Path:
        """An update killed after it replaced alpha, as it journaled beta's install; alpha's installed copy."""
        self.deployed_before("first")
        self.skills("second")
        self.interrupted(self.killed_while_journaling("install", "beta"))
        return self.skills_dir / "alpha"

    def committed(self) -> Path:
        """An update killed after its commit, before it settled a backup; alpha's installed copy."""
        self.deployed_before("first")
        self.skills("second")
        self.interrupted(mock.patch.object(journal, "finish_backup", side_effect=SystemExit(1)))
        return self.skills_dir / "alpha"

    @staticmethod
    def killed_after_deleting(count: int, deleted: list[str]) -> Any:
        """fsops.remove_file, naming each file it deletes in `deleted`, killed as it is asked for one past `count`."""
        real = fsops.remove_file

        def remove_file(path: Path) -> None:
            if len(deleted) == count:
                raise Killed
            deleted.append(path.name)
            real(path)

        return mock.patch.object(fsops, "remove_file", remove_file)

    def fresh_home(self) -> None:
        fsops.remove(self.home / ".claude")
        fsops.remove(self.home / ".agents")

    def assert_settled(self, result: Result) -> None:
        """Nothing of the interrupted run is left, and each skill is the source's own, with no `.DS_Store`."""
        self.assertNotIn("mismatch", result.output)
        self.assertNotIn("Cannot rollback", result.output)
        self.assertEqual([], list(self.paths.staging_root.iterdir()))
        self.assertEqual([], [path.name for path in self.skills_dir.iterdir() if ".deploying-" in path.name])
        for name in ("alpha", "beta"):
            self.assertEqual((self.source / "skills" / name / "SKILL.md").read_text(encoding="utf-8"), self.text(name))
            self.assertFalse((self.skills_dir / name / ".DS_Store").exists())

    def text(self, name: str) -> str:
        return (self.skills_dir / name / "SKILL.md").read_text(encoding="utf-8")

    def assert_stops_keeping_everything(self, *lines: str) -> str:
        before = tree_state(self.skills_dir)
        result = self.deploy_fails("--all", pattern="Recovery has unreconciled entries", changes_home=STOPPED)
        for line in lines:
            self.assertIn(line, result.output)
        self.assertEqual(before, tree_state(self.skills_dir))
        return result.output

    # What is proven the run's own is recovered.

    def test_an_uncommitted_first_install_is_rolled_back(self) -> None:
        alpha = self.uncommitted()
        self.assertEqual(FINDER_BYTES, (alpha / ".DS_Store").read_bytes())
        result = self.deploy_ok("--all")
        self.assertIn("(rolling back)", result.output)
        self.assert_settled(result)

    def test_an_uncommitted_update_is_rolled_back_to_the_previous_copies(self) -> None:
        self.uncommitted_update()
        result = self.deploy_ok("--all")
        self.assertIn("(rolling back)", result.output)
        self.assert_settled(result)
        # The rollback put the first copies back whole, and the deployment after it replaced them and kept them.
        for name in ("alpha", "beta"):
            [kept] = (self.skills_dir / ".backups").glob(f"*/{name}")
            self.assertIn(f"{name} first", (kept / "SKILL.md").read_text(encoding="utf-8"))
            self.assertEqual(FINDER_BYTES, (kept / ".DS_Store").read_bytes())

    def test_a_committed_run_is_completed_and_its_previous_copies_kept(self) -> None:
        self.committed()
        result = self.deploy_ok("--all")
        self.assertIn("(completing finalization)", result.output)
        self.assertNotIn("mismatch", result.output)
        self.assertEqual([], list(self.paths.staging_root.iterdir()))
        for name in ("alpha", "beta"):
            self.assertIn(f"{name} second", self.text(name))
            [kept] = (self.skills_dir / ".backups").glob(f"*/{name}")
            self.assertIn(f"{name} first", (kept / "SKILL.md").read_text(encoding="utf-8"))
            self.assertEqual(FINDER_BYTES, (kept / ".DS_Store").read_bytes())
            # A copy its deployment left as it was is never called changed.
            self.assertIn(f"{name}'s previous copy holds .DS_Store", result.output)
            self.assertNotIn(f"{name} changed after run", result.output)

    def test_a_committed_first_install_is_completed(self) -> None:
        # It replaced nothing, so verifying its copies is all that is left of it.
        self.configured()
        self.skills("first")
        self.interrupted(mock.patch.object(journal, "clear_run", side_effect=SystemExit(1)))
        result = self.deploy_ok("--all")
        self.assertIn("(completing finalization)", result.output)
        self.assertNotIn("WARNING", result.output)
        self.assertEqual([], list(self.paths.staging_root.iterdir()))
        self.assertEqual(FINDER_BYTES, (self.skills_dir / "alpha" / ".DS_Store").read_bytes())

    def test_a_recovery_killed_partway_through_deleting_such_a_copy_is_finished_by_the_next(self) -> None:
        for removed in (1, 2):
            with self.subTest(removed=removed):
                self.uncommitted()
                deleted: list[str] = []
                with self.killed_after_deleting(removed, deleted), self.assertRaises(Killed):
                    self.deploy("--all", changes_home="recovery is killed")
                self.assertEqual([".DS_Store", "SKILL.md"][:removed], deleted)
                self.assertFalse((self.skills_dir / "alpha").exists())
                result = self.deploy_ok("--all")
                self.assertNotIn("What is left of", result.output)
                self.assert_settled(result)
                self.fresh_home()

    def test_an_update_that_only_added_finders_file_is_rolled_back(self) -> None:
        # The installed copy matches the previous one's hash without the file, and the run's own hash with it.
        self.deployed_before("same", finder=False)
        self.skills("same")
        self.interrupted(self.killed_while_journaling("install", "beta"))
        self.assert_settled(self.deploy_ok("--all"))

    def test_a_replayed_rollback_of_an_update_that_only_dropped_finders_file_keeps_the_restored_copy(self) -> None:
        # The restored copy matches the run's hash without the file, and its own hash, the previous copy's, with it.
        self.deployed_before("same")
        self.skills("same", finder=False)
        self.interrupted(self.killed_while_journaling("install", "beta"))
        with mock.patch.object(journal, "clear_run", side_effect=Killed), self.assertRaises(Killed):
            self.deploy("--all", changes_home="recovery is killed once it rolled the run back")
        restored = {name: tree_state(self.skills_dir / name) for name in ("alpha", "beta")}
        self.assertEqual(FINDER_BYTES, (self.skills_dir / "alpha" / ".DS_Store").read_bytes())
        # Killed at the same point, before its deployment replaces them, the second recovery shows what it kept.
        with mock.patch.object(journal, "clear_run", side_effect=Killed), self.assertRaises(Killed):
            self.deploy("--all", changes_home="recovery is killed once it replayed the rollback")
        self.assertEqual(restored, {name: tree_state(self.skills_dir / name) for name in ("alpha", "beta")})
        result = self.deploy_ok("--all")
        self.assertNotIn("Cannot rollback", result.output)
        self.assertEqual([], list(self.paths.staging_root.iterdir()))

    # What anything was changed in or added to since is not, and stays.

    def finder_rewrote_it(self, copy: Path) -> None:
        (copy / ".DS_Store").write_bytes(FINDER_BYTES + b"\x00moved icons")

    def finder_wrote_another(self, copy: Path) -> None:
        (copy / "references" / ".DS_Store").write_bytes(FINDER_BYTES)

    def the_user_wrote_their_own(self, copy: Path) -> None:
        (copy / ".DS_Store").write_bytes(b"my own notes\n")

    def the_user_edited_the_skill(self, copy: Path) -> None:
        self.write(copy / "SKILL.md", "my own edit\n")

    @property
    def changes(self) -> tuple[Callable[[Path], None], ...]:
        return (
            self.finder_rewrote_it,
            self.finder_wrote_another,
            self.the_user_wrote_their_own,
            self.the_user_edited_the_skill,
        )

    def test_an_installed_copy_changed_since_stops_the_rollback(self) -> None:
        for change in self.changes:
            with self.subTest(change=change.__name__):
                change(self.uncommitted())
                self.assert_stops_keeping_everything("WARNING: Cannot rollback install of alpha (hash mismatch)")
                self.fresh_home()

    def test_a_previous_copy_changed_since_stops_the_rollback(self) -> None:
        self.uncommitted_update()
        self.finder_rewrote_it(self.skills_dir / "beta.deploying-bak")
        before = tree_state(self.skills_dir / "beta.deploying-bak")
        result = self.deploy_fails("--all", pattern="Recovery has unreconciled entries", changes_home=STOPPED)
        self.assertIn("WARNING: Backup hash mismatch for beta during rollback", result.output)
        self.assertEqual(before, tree_state(self.skills_dir / "beta.deploying-bak"))

    def test_a_committed_copy_changed_since_stops_the_completion(self) -> None:
        for change in self.changes:
            with self.subTest(change=change.__name__):
                change(self.committed())
                before = tree_state(self.skills_dir)
                result = self.deploy_fails("--all", pattern="Install verification failed", changes_home=STOPPED)
                self.assertIn("WARNING: Installed alpha hash mismatch", result.output)
                self.assertEqual(before, tree_state(self.skills_dir))
                self.fresh_home()

    def test_a_pyc_beside_finders_file_stops_the_rollback_naming_it_alone(self) -> None:
        # The hash counting the .DS_Store still matches, since it leaves the .pyc out, so the .pyc is not proven.
        alpha = self.uncommitted()
        (alpha / "local.pyc").write_bytes(b"\x00user bytecode")
        self.assert_stops_keeping_everything(
            "WARNING: Cannot rollback install of alpha: it holds local.pyc, which the deployer's comparison leaves out"
        )

    def test_a_file_the_comparison_leaves_out_whose_name_holds_the_separator_reads_as_one_file(self) -> None:
        alpha = self.uncommitted()
        for name in ("a, b.pyc", "c.pyc"):
            (alpha / name).write_bytes(b"\x00user bytecode")
        self.assert_stops_keeping_everything(
            'WARNING: Cannot rollback install of alpha: it holds "a, b.pyc", c.pyc, which the deployer\'s comparison '
            "leaves out"
        )

    def test_finders_file_in_a_copy_whose_run_never_shipped_one_stops_the_rollback(self) -> None:
        # The journaled hash counts none, so nothing proves this one the run's.
        self.configured()
        self.skills("first", finder=False)
        with self.killed_while_journaling("install", "beta"), self.assertRaises(SystemExit):
            self.deploy("--all", changes_home="the run is killed")
        (self.skills_dir / "alpha" / ".DS_Store").write_bytes(FINDER_BYTES)
        self.assert_stops_keeping_everything(
            "WARNING: Cannot rollback install of alpha: it holds .DS_Store, which the deployer's comparison leaves out"
        )
