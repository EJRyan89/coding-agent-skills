from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from unittest import mock

from harness import DeployerTestCase, Result, forward, tree_state, without_kept_lock_file

from deployer import fsops, hashing, journal, pipeline, platform_support
from deployer.names import transient_name

# The reason an unmodified owned copy's plan line gives when it holds what the hash leaves out, written out so the
# report is held to the words a user reads, not to the constant the planner uses.
HELD = "holds files the comparison leaves out, previous copy backed up"

# The first bytes macOS writes in an AppleDouble sidecar on a FAT, exFAT, or SMB volume, written out so the deployer is
# held to the bytes macOS writes, not to the constant it uses.
SIDECAR_BYTES = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"
# The first bytes of a .DS_Store Finder wrote, its alignment word and "Bud1", then more of its store, written out so the
# deployer is held to the bytes Finder writes, not to the constant it uses.
FINDER_BYTES = b"\x00\x00\x00\x01Bud1\x00\x00\x10\x00\x00\x00\x08\x00"


class CoreLifecycleTests(DeployerTestCase):
    def test_fresh_install_expands_tokens_creates_manifest_and_leaves_source_unchanged(self) -> None:
        self.make_source_json(shared_assets={"shared-doc.md": "owner"})
        self.make_skill(
            "alpha",
            "Path is {{HOME}}/.claude and repos at {{REPOS_ROOT}}/stuff",
            ["HOME", "REPOS_ROOT"],
            ["shared-doc.md"],
        )
        self.make_shared_asset("shared-doc.md", "Shared at {{HOME}}")
        self.make_config()
        self.deploy_ok("--all")
        text = self.skill_text("alpha")
        self.assertIn(forward(self.home), text)
        self.assertIn(forward(self.repos), text)
        self.assertNotIn("{{", text)
        self.assertIn("alpha", self.owned("skills"))
        self.assertTrue((self.skills_dir / "shared-doc.md").is_file())
        self.assertIn("{{HOME}}", (self.source / "skills" / "alpha" / "SKILL.md").read_text(encoding="utf-8"))

    def test_upgrade_replaces_changed_template(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Path is {{HOME}}", ["HOME"])
        self.make_config()
        self.deploy_ok("--all")
        self.make_config(repos_root=self.root / "repos2")
        self.make_skill("alpha", "Updated path is {{HOME}} v2", ["HOME"])
        self.deploy_ok("--all")
        self.assertIn("Updated path", self.skill_text("alpha"))
        self.assertIn("v2", self.skill_text("alpha"))

    def test_modified_skill_is_skipped(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Path is {{HOME}}", ["HOME"])
        self.make_config()
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "# user modification\n")
        result = self.deploy_ok("--all")
        self.assertIn(
            "alpha (modified since last deploy)",
            self.report_groups(result.output, "DEPLOYED")["SKIPPED"],
        )
        self.assertIn("user modification", self.skill_text("alpha"))

    def test_bytecode_cache_does_not_count_as_a_modification(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Path is {{HOME}}", ["HOME"])
        self.make_config()
        self.deploy_ok("--all")
        cache = self.skills_dir / "alpha" / "scripts" / "__pycache__"
        cache.mkdir(parents=True)
        (cache / "tool.cpython-312.pyc").write_bytes(b"\x00bytecode")
        (self.skills_dir / "alpha" / "stray.pyc").write_bytes(b"\x00bytecode")
        self.make_skill("alpha", "Updated path is {{HOME}} v2", ["HOME"])
        result = self.deploy_ok("--all")
        self.assertNotIn("SKIPPED", self.report_groups(result.output, "DEPLOYED"))
        self.assertIn("v2", self.skill_text("alpha"))

    def test_force_overwrites_and_retains_backup(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Path is {{HOME}}", ["HOME"])
        self.make_config()
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "# user modification\n")
        self.deploy_ok("--all", "--force")
        self.assertNotIn("user modification", self.skill_text("alpha"))
        backups = list((self.skills_dir / ".backups").glob("*/alpha/SKILL.md"))
        self.assertEqual(1, len(backups))
        self.assertIn("user modification", backups[0].read_text(encoding="utf-8"))

    def test_force_item_forces_only_the_named_skill(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha {{HOME}}", ["HOME"])
        self.make_skill("beta", "Beta {{HOME}}", ["HOME"])
        self.make_config()
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "# mod alpha\n")
        self.append(self.skills_dir / "beta" / "SKILL.md", "# mod beta\n")
        self.deploy_ok("--all", "--force-item", "alpha")
        self.assertNotIn("mod alpha", self.skill_text("alpha"))
        self.assertIn("mod beta", self.skill_text("beta"))

    def test_byte_identical_unmanaged_skill_is_adopted(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "No tokens here")
        self.make_config()
        (self.skills_dir / "alpha").mkdir(parents=True)
        (self.skills_dir / "alpha" / "SKILL.md").write_bytes(
            (self.source / "skills" / "alpha" / "SKILL.md").read_bytes()
        )
        result = self.deploy_ok("--all")
        self.assertIn("alpha", self.owned("skills"))
        self.assertIn("ADOPTED (1):\n  alpha (byte-identical)\n", result.output)
        self.assertFalse((self.skills_dir / ".backups").exists(), "a copy holding nothing left out keeps no backup")

    def plant_left_out(self, folder: Path) -> None:
        """What the tree hash leaves out, planted in folder: a sourceless .pyc, a bytecode cache, and a sidecar."""
        (folder / "local.pyc").write_bytes(b"\x00user bytecode")
        (folder / "__pycache__").mkdir()
        (folder / "__pycache__" / "x.pyc").write_bytes(b"\x00cache")
        (folder / "._SKILL.md").write_bytes(SIDECAR_BYTES)

    def assert_settled(self, result: Result, planted: str, plain: str) -> None:
        """The run kept planted's previous copy, with everything plant_left_out planted, under .backups, and said so in
        its report and a warning, and deleted plain's, which held nothing left out, leaving nothing of it behind."""
        kept = sorted((self.skills_dir / ".backups").glob("*/*"))
        self.assertEqual([planted], [path.name for path in kept], result.output)
        self.assertEqual(b"\x00user bytecode", (kept[0] / "local.pyc").read_bytes())
        self.assertEqual(b"\x00cache", (kept[0] / "__pycache__" / "x.pyc").read_bytes())
        self.assertEqual(SIDECAR_BYTES, (kept[0] / "._SKILL.md").read_bytes())
        kept_at = f".backups/{kept[0].parent.name}/{planted}"
        self.assertIn(f"BACKED UP (1):\n  {planted}: {kept_at}\n", result.output)
        warnings = " ".join(result.stderr.split()).split("WARNING: ")[1:]
        self.assertEqual(
            [
                f"{planted}'s previous copy holds ._SKILL.md, which the deployer's comparison leaves out, so it was "
                f"kept at {kept_at} instead of being deleted."
            ],
            [warning.strip() for warning in warnings],
        )
        leftovers = [path.name for path in self.skills_dir.iterdir() if path.name.startswith((".", plain + "."))]
        self.assertEqual([".backups", ".deploy-manifest.json"], sorted(leftovers), "no transient copy is left")

    def unmanaged_copy(self, name: str) -> Path:
        """An unmanaged copy of name identical to what the source renders."""
        folder = self.skills_dir / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_bytes((self.source / "skills" / name / "SKILL.md").read_bytes())
        return folder

    def test_an_adopted_copy_holding_what_its_comparison_leaves_out_is_backed_up_not_called_byte_identical(
        self,
    ) -> None:
        self.make_source_json()
        self.make_skill("alpha", "No tokens here")
        self.make_skill("plain", "Plain")
        self.make_config()
        self.plant_left_out(self.unmanaged_copy("alpha"))
        self.unmanaged_copy("plain")
        dry = self.deploy_ok("--all", "--dry-run")
        adopted = [
            "alpha (identical but for files the comparison leaves out, previous copy backed up)",
            "plain (byte-identical)",
        ]
        self.assertEqual(adopted, self.report_groups(dry.output, "DRY RUN")["ADOPT"])
        result = self.deploy_ok("--all")
        self.assertEqual(["alpha", "plain"], sorted(self.owned("skills")))
        self.assertEqual(adopted, self.report_groups(result.output, "DEPLOYED")["ADOPTED"])
        self.assert_settled(result, "alpha", "plain")

    def test_an_unmodified_owned_copy_holding_what_its_comparison_leaves_out_is_backed_up_on_update(self) -> None:
        self.make_source_json()
        for name in ("alpha", "plain"):
            self.make_skill(name, f"{name} v1")
        self.make_config()
        self.deploy_ok("--all")
        self.plant_left_out(self.skills_dir / "alpha")
        for name in ("alpha", "plain"):
            self.make_skill(name, f"{name} v2")
        # The dry run names the backup the deployment keeps, so it shows what the deployment will do.
        updated = [f"alpha ({HELD})", "plain"]
        self.assertEqual(updated, self.report_groups(self.deploy_ok("--all", "--dry-run").output, "DRY RUN")["UPDATE"])
        result = self.deploy_ok("--all")
        self.assertEqual(updated, self.report_groups(result.output, "DEPLOYED")["UPDATED"])
        self.assertIn("v2", self.skill_text("alpha"))
        self.assert_settled(result, "alpha", "plain")

    def test_an_owned_copy_holding_a_ds_store_finder_wrote_is_updated_and_its_previous_copy_kept(self) -> None:
        # The comparison leaves Finder's .DS_Store out, so the copy is unmodified and updated, never skipped;
        # the file holds the user's view settings, so the previous copy is kept rather than deleted.
        self.make_source_json()
        self.make_skill("alpha", "alpha v1")
        self.make_config()
        self.deploy_ok("--all")
        (self.skills_dir / "alpha" / ".DS_Store").write_bytes(FINDER_BYTES)
        self.make_skill("alpha", "alpha v2")
        result = self.deploy_ok("--all")
        self.assertEqual([f"alpha ({HELD})"], self.report_groups(result.output, "DEPLOYED")["UPDATED"])
        self.assertIn("v2", self.skill_text("alpha"))
        kept = sorted((self.skills_dir / ".backups").glob("*/*"))
        self.assertEqual(["alpha"], [path.name for path in kept], result.output)
        self.assertEqual(FINDER_BYTES, (kept[0] / ".DS_Store").read_bytes())
        self.assertIn(
            f"WARNING: alpha's previous copy holds .DS_Store, which the deployer's comparison leaves out, so it was "
            f"kept at .backups/{kept[0].parent.name}/alpha instead of being deleted.",
            " ".join(result.stderr.split()),
        )

    def deploy_before_ds_store_was_left_out(self, *names: str) -> None:
        """Deploy names from a source whose folders hold Finder's .DS_Store, as a deployer that read it as the skill's
        own did: it shipped the file and recorded a hash counting it."""
        self.make_source_json()
        for name in names:
            self.make_skill(name, f"{name} v1")
            (self.source / "skills" / name / ".DS_Store").write_bytes(FINDER_BYTES)
        self.make_config()
        with mock.patch("ds_store.is_ds_store", return_value=False):
            self.deploy_ok("--all")
        for name in names:
            self.assertEqual(FINDER_BYTES, (self.skills_dir / name / ".DS_Store").read_bytes())

    def test_a_copy_deployed_with_finders_ds_store_before_it_was_left_out_is_updated_and_removed_unforced(
        self,
    ) -> None:
        # The transition: the hash recorded then counted the .DS_Store the deployment shipped, and the comparison now
        # leaves it out, so an untouched copy is matched against the hash counting it rather than skipped as modified.
        self.deploy_before_ds_store_was_left_out("alpha", "beta")
        self.make_skill("alpha", "alpha v2")
        self.remove_skill("beta")
        result = self.deploy_ok("--all")
        groups = self.report_groups(result.output, "DEPLOYED")
        self.assertEqual([f"alpha ({HELD})"], groups["UPDATED"])
        self.assertEqual([f"beta (deselected or absent from source, {HELD})"], groups["REMOVED"])
        self.assertNotIn("SKIPPED", groups)
        self.assertIn("v2", self.skill_text("alpha"))
        self.assertFalse((self.skills_dir / "beta").exists())
        kept = sorted(path.name for path in (self.skills_dir / ".backups").glob("*/*"))
        self.assertEqual(["alpha", "beta"], kept, result.output)
        # The manifest now records the hash leaving it out, so the next run matches the copy without the transition.
        with mock.patch.object(hashing, "hash_counting_ds_store", side_effect=AssertionError("computed")):
            again = self.deploy_ok("--all")
        self.assertEqual(["alpha"], self.report_groups(again.output, "DEPLOYED")["UNCHANGED"])

    def test_a_copy_deployed_with_finders_ds_store_and_then_edited_is_still_modified(self) -> None:
        self.deploy_before_ds_store_was_left_out("alpha")
        (self.skills_dir / "alpha" / "SKILL.md").write_text("edited by the user\n", encoding="utf-8")
        self.make_skill("alpha", "alpha v2")
        result = self.deploy_ok("--all")
        self.assertEqual(
            ["alpha (modified since last deploy)"], self.report_groups(result.output, "DEPLOYED")["SKIPPED"]
        )
        self.assertEqual("edited by the user\n", self.skill_text("alpha"))

    def test_a_copy_holding_no_finders_ds_store_never_computes_the_hash_counting_one(self) -> None:
        # Each copy that differs from its recorded hash without one, a user's edit or another .DS_Store, is judged as
        # before, and the hash counting a .DS_Store is never computed for it.
        self.make_source_json()
        for name in ("alpha", "beta", "plain"):
            self.make_skill(name, f"{name} v1")
        self.make_config()
        self.deploy_ok("--all")
        (self.skills_dir / "alpha" / "SKILL.md").write_text("edited by the user\n", encoding="utf-8")
        (self.skills_dir / "beta" / ".DS_Store").write_bytes(b"my own notes\n")
        for name in ("alpha", "beta", "plain"):
            self.make_skill(name, f"{name} v2")
        with mock.patch.object(hashing, "hash_counting_ds_store", side_effect=AssertionError("computed")):
            result = self.deploy_ok("--all")
        groups = self.report_groups(result.output, "DEPLOYED")
        self.assertEqual(
            ["alpha (modified since last deploy)", "beta (modified since last deploy)"], sorted(groups["SKIPPED"])
        )
        self.assertEqual(["plain"], groups["UPDATED"])

    def test_an_unmodified_owned_copy_holding_what_its_comparison_leaves_out_is_backed_up_on_removal(self) -> None:
        self.make_source_json()
        for name in ("alpha", "beta", "plain"):
            self.make_skill(name, name)
        self.make_config()
        self.deploy_ok("--all")
        self.plant_left_out(self.skills_dir / "alpha")
        selection = self.selection_number("beta") + "\n"
        removed = [
            f"alpha (deselected or absent from source, {HELD})",
            "plain (deselected or absent from source)",
        ]
        dry = self.deploy_ok("--dry-run", stdin=selection)
        self.assertEqual(removed, self.report_groups(dry.output, "DRY RUN")["REMOVE"])
        result = self.deploy_ok(stdin=selection)
        self.assertEqual(removed, self.report_groups(result.output, "DEPLOYED")["REMOVED"])
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assert_settled(result, "alpha", "plain")

    def test_an_unmodified_owned_copy_holding_what_its_comparison_leaves_out_is_backed_up_on_rename(self) -> None:
        self.make_source_json()
        for name in ("alpha", "plain"):
            self.make_skill(name, name)
        self.make_config()
        self.deploy_ok("--all")
        self.plant_left_out(self.skills_dir / "alpha")
        for old, new in (("alpha", "omega"), ("plain", "renamed")):
            self.remove_skill(old)
            self.make_skill(new, old)
        self.make_source_json(renamed={"alpha": "omega", "plain": "renamed"})
        renamed = [f"omega (from alpha, {HELD})", "renamed (from plain)"]
        self.assertEqual(renamed, self.report_groups(self.deploy_ok("--all", "--dry-run").output, "DRY RUN")["RENAME"])
        result = self.deploy_ok("--all")
        self.assertEqual(renamed, self.report_groups(result.output, "DEPLOYED")["RENAMED"])
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assert_settled(result, "alpha", "plain")

    def assert_adapter_kept(self, result: Result) -> None:
        """The run kept alpha's runtime adapter's previous copy, with what plant_left_out planted, and only that."""
        self.assertFalse((self.skills_dir / ".backups").exists(), result.output)
        kept = sorted((self.agents_dir / ".backups").glob("*/*"))
        self.assertEqual(["alpha"], [path.name for path in kept], result.output)
        self.assertEqual(b"\x00user bytecode", (kept[0] / "local.pyc").read_bytes())
        self.assertIn(
            f"WARNING: alpha's previous copy holds ._SKILL.md, which the deployer's comparison leaves out, so it was "
            f"kept at .backups/{kept[0].parent.name}/alpha instead of being deleted.",
            " ".join(result.stderr.split()),
        )

    def test_a_runtime_adapter_holding_what_its_comparison_leaves_out_keeps_its_own_line_on_update(self) -> None:
        # The skill's own copy holds nothing left out, so only the adapter's line names the backup the run keeps.
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        self.deploy_ok("--all")
        self.plant_left_out(self.agents_dir / "alpha")
        self.make_skill("alpha", "Alpha", description='"Alpha, described anew"')
        updated = ["alpha", f"alpha (runtime adapter, {HELD})"]
        self.assertEqual(updated, self.report_groups(self.deploy_ok("--all", "--dry-run").output, "DRY RUN")["UPDATE"])
        result = self.deploy_ok("--all")
        self.assertEqual(updated, self.report_groups(result.output, "DEPLOYED")["UPDATED"])
        self.assert_adapter_kept(result)

    def test_a_runtime_adapter_holding_what_its_comparison_leaves_out_keeps_its_own_line_on_removal(self) -> None:
        self.make_source_json()
        for name in ("alpha", "beta"):
            self.make_skill(name, name)
        self.make_config()
        self.deploy_ok("--all")
        self.plant_left_out(self.agents_dir / "alpha")
        selection = self.selection_number("beta") + "\n"
        removed = ["alpha (deselected or absent from source)", f"alpha (runtime adapter, obsolete, {HELD})"]
        self.assertEqual(
            removed, self.report_groups(self.deploy_ok("--dry-run", stdin=selection).output, "DRY RUN")["REMOVE"]
        )
        result = self.deploy_ok(stdin=selection)
        self.assertEqual(removed, self.report_groups(result.output, "DEPLOYED")["REMOVED"])
        self.assert_adapter_kept(result)

    def test_a_runtime_adapter_holding_what_its_comparison_leaves_out_keeps_its_own_line_on_adoption(self) -> None:
        # The manifest is moved aside, so the next run adopts what it finds. Only the adapter's folder holds a
        # left-out file, so only the adapter's line names the backup the run keeps.
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        self.deploy_ok("--all")
        self.plant_left_out(self.agents_dir / "alpha")
        (self.skills_dir / ".deploy-manifest.json").unlink()
        adopted = [
            "alpha (byte-identical)",
            "alpha (runtime adapter, identical but for files the comparison leaves out, previous copy backed up)",
        ]
        self.assertEqual(adopted, self.report_groups(self.deploy_ok("--all", "--dry-run").output, "DRY RUN")["ADOPT"])
        result = self.deploy_ok("--all")
        self.assertEqual(adopted, self.report_groups(result.output, "DEPLOYED")["ADOPTED"])
        self.assert_adapter_kept(result)

    def test_a_copy_holding_what_its_comparison_leaves_out_stays_beside_its_item_when_it_cannot_be_kept(
        self,
    ) -> None:
        # Fails closed: a backup that cannot be moved under .backups stays where it is, never deleted.
        self.make_source_json()
        self.make_skill("alpha", "Alpha v1")
        self.make_config()
        self.deploy_ok("--all")
        self.plant_left_out(self.skills_dir / "alpha")
        self.make_skill("alpha", "Alpha v2")
        real_move = fsops.move

        def move(source: Path, destination: Path) -> None:
            if ".backups" in destination.parts:
                raise PermissionError(13, "Access is denied", str(destination))
            real_move(source, destination)

        with mock.patch.object(fsops, "move", side_effect=move):
            result = self.deploy_ok("--all")
        beside = self.skills_dir / transient_name("alpha")
        self.assertEqual(b"\x00user bytecode", (beside / "local.pyc").read_bytes())
        self.assertEqual(SIDECAR_BYTES, (beside / "._SKILL.md").read_bytes())
        self.assertIn("alpha's previous copy is kept at", result.stderr)

    def test_an_unusable_backups_folder_refuses_an_adoption_before_anything_changes(self) -> None:
        # Fails closed before the first change: the copy a run must keep has nowhere to go.
        self.make_source_json()
        self.make_skill("alpha", "No tokens here")
        self.make_config()
        (self.skills_dir / "alpha").mkdir(parents=True)
        (self.skills_dir / "alpha" / "SKILL.md").write_bytes(
            (self.source / "skills" / "alpha" / "SKILL.md").read_bytes()
        )
        self.plant_left_out(self.skills_dir / "alpha")
        self.write(self.skills_dir / ".backups", "not a folder\n")
        before = tree_state(self.home)
        result = self.deploy("--all")
        self.assertNotEqual(0, result.code)
        self.assertIn("Backup path is not a directory", result.stderr)
        self.assertEqual(before, without_kept_lock_file(self.home, before, tree_state(self.home)))

    def test_differing_unmanaged_skill_is_skipped_with_diff(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Template content")
        self.make_config()
        (self.skills_dir / "alpha").mkdir(parents=True)
        self.write(self.skills_dir / "alpha" / "SKILL.md", "---\nname: alpha\n---\n\nDifferent content\n")
        result = self.deploy_ok("--all")
        self.assertRegex(
            result.output, r"SKIPPED \(1\):\n  alpha \(unmanaged and differs from the rendered skill\)\n--- "
        )
        self.assertIn("+Template content", result.output)
        self.assertIn("Different content", self.skill_text("alpha"))
        self.assertNotIn("alpha", self.owned("skills"))

    def test_force_item_replaces_differing_unmanaged_skill_with_backup(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Template content")
        self.make_config()
        (self.skills_dir / "alpha").mkdir(parents=True)
        self.write(self.skills_dir / "alpha" / "SKILL.md", "Different content\n")
        result = self.deploy_ok("--all", "--force-item", "alpha")
        self.assertIn("Template content", self.skill_text("alpha"))
        self.assertIn(
            "alpha (forced, was unmanaged, previous copy backed up)",
            self.report_groups(result.output, "DEPLOYED")["REPLACED"],
        )
        self.assertEqual(1, len(list((self.skills_dir / ".backups").glob("*/alpha/SKILL.md"))))
        self.assertIn("alpha", self.owned("skills"))

    def deploy_losing_the_previous_copy(self, *arguments: str, lost: Path | None = None) -> str:
        """The output of a deployment whose previous copy of alpha, or what `lost` names, is removed as it commits, as
        a user told that it was stale did."""
        real = pipeline._commit_manifest

        def commit(*rest: Any, **keywords: Any) -> None:
            real(*rest, **keywords)
            fsops.remove(lost or self.skills_dir / "alpha.deploying-bak")

        with mock.patch.object(pipeline, "_commit_manifest", commit):
            return self.deploy_ok("--all", *arguments).output

    def test_a_forced_replacement_whose_backup_is_gone_says_so_and_never_claims_one(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Template content")
        self.make_config()
        self.write(self.skills_dir / "alpha" / "SKILL.md", "Different content\n")
        output = self.deploy_losing_the_previous_copy("--force-item", "alpha")
        self.assertEqual(
            ["alpha (forced, was unmanaged, no backup kept)"], self.report_groups(output, "DEPLOYED")["REPLACED"]
        )
        self.assertNotIn("BACKED UP", output)
        shown = platform_support.normalize(self.skills_dir / "alpha.deploying-bak")
        self.assertIn(f"WARNING: No backup of alpha was kept: its previous copy is gone from {shown}.", output)

    def test_an_update_whose_held_copy_is_gone_never_claims_a_backup(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        self.deploy_ok("--all")
        self.write(self.skills_dir / "alpha" / "__pycache__" / "a.cpython-312.pyc", "bytecode")
        self.make_skill("alpha", "Alpha, next version")
        output = self.deploy_losing_the_previous_copy()
        self.assertEqual(
            ["alpha (holds files the comparison leaves out, no backup kept)"],
            self.report_groups(output, "DEPLOYED")["UPDATED"],
        )

    def test_an_update_that_deletes_a_copy_it_planned_to_keep_never_claims_a_backup(self) -> None:
        # What the copy was to be kept for is gone from it by then, so it is deleted as an unchanged one.
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        self.deploy_ok("--all")
        self.write(self.skills_dir / "alpha" / "local.pyc", "bytecode")
        self.make_skill("alpha", "Alpha, next version")
        transient = self.skills_dir / "alpha.deploying-bak"
        output = self.deploy_losing_the_previous_copy(lost=transient / "local.pyc")
        self.assertEqual(
            ["alpha (holds files the comparison leaves out, no backup kept)"],
            self.report_groups(output, "DEPLOYED")["UPDATED"],
        )
        self.assertFalse(transient.exists())
        self.assertFalse((self.skills_dir / ".backups").exists())
        self.assertNotIn("WARNING", output)

    def test_a_rename_whose_held_copy_is_gone_never_claims_a_backup(self) -> None:
        # The copy it replaced stood under the old name, which the item's line gives second.
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        self.deploy_ok("--all")
        self.write(self.skills_dir / "alpha" / "local.pyc", "bytecode")
        self.remove_skill("alpha")
        self.make_skill("omega", "Alpha")
        self.make_source_json(renamed={"alpha": "omega"})
        self.assertEqual(
            ["omega (from alpha, holds files the comparison leaves out, no backup kept)"],
            self.report_groups(self.deploy_losing_the_previous_copy(), "DEPLOYED")["RENAMED"],
        )

    def test_a_runtime_adapter_whose_held_copy_is_gone_keeps_its_own_line_and_claims_no_backup(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        self.deploy_ok("--all")
        self.write(self.agents_dir / "alpha" / "local.pyc", "bytecode")
        self.make_skill("alpha", "Alpha", description='"Alpha, described anew"')
        output = self.deploy_losing_the_previous_copy(lost=self.agents_dir / "alpha.deploying-bak")
        self.assertEqual(
            ["alpha", "alpha (runtime adapter, holds files the comparison leaves out, no backup kept)"],
            self.report_groups(output, "DEPLOYED")["UPDATED"],
        )

    def test_redeploy_without_changes_leaves_no_lock_or_staging(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        self.deploy_ok("--all")
        self.deploy_ok("--all")
        self.assertFalse((self.home / ".claude" / "deployer" / ".deploy.lock.d").exists())
        self.assertEqual([], list((self.home / ".claude" / "deployer" / "staging").iterdir()))

    def test_a_redeploy_with_nothing_to_change_leaves_every_item_as_it_is(self) -> None:
        self.make_source_json(shared_assets={"guide.md": "owner"})
        self.make_shared_asset("guide.md")
        self.make_agent("reviewer")
        directory = self.make_skill("alpha", "Alpha", shared_deps=["guide.md"], agent_deps=["reviewer"])
        self.write(directory / "scripts" / "tool.py", "print('tool')\n")
        self.make_config()
        self.deploy_ok("--all")
        first_run = self.manifest()["last_run_id"]
        # What running an installed script leaves, and the hash of the installed skill ignores.
        cache = self.skills_dir / "alpha" / "scripts" / "__pycache__" / "tool.cpython-311.pyc"
        cache.parent.mkdir()
        cache.write_bytes(b"bytecode")
        roots = (self.skills_dir, self.agents_dir, self.claude_agents_dir)
        before = [tree_state(root) for root in roots]
        identity = (self.skills_dir / "alpha" / "SKILL.md").stat()
        with (
            mock.patch.object(fsops, "move", wraps=fsops.move) as moved,
            mock.patch.object(journal.Journal, "backup", autospec=True, side_effect=journal.Journal.backup) as backed,
            mock.patch.object(journal.Journal, "install", autospec=True, side_effect=journal.Journal.install) as put,
        ):
            result = self.deploy_ok("--all")
        self.assertEqual(
            {"UNCHANGED": ["alpha", "guide.md (shared asset)", "reviewer.md (agent)"]},
            self.report_groups(result.output, "DEPLOYED"),
        )
        self.assertEqual((0, 0, 0), (moved.call_count, backed.call_count, put.call_count), moved.call_args_list)
        manifest = self.manifest_file.relative_to(self.skills_dir).as_posix()
        after = [tree_state(root) for root in roots]
        for state in (before[0], after[0]):
            state.pop(manifest)
        self.assertEqual(before, after)
        self.assertEqual(b"bytecode", cache.read_bytes())
        renamed = (self.skills_dir / "alpha" / "SKILL.md").stat()
        self.assertEqual((identity.st_dev, identity.st_ino), (renamed.st_dev, renamed.st_ino))
        self.assertNotEqual(first_run, self.manifest()["last_run_id"])
        self.assertEqual(["guide.md"], self.owned("skills")["alpha"]["shared_deps"])


class RunIdTests(DeployerTestCase):
    def test_the_run_id_and_deployed_at_both_use_utc(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        # A UTC instant no local clock shows today, so a run ID taken from the local time cannot match it.
        utc = time.struct_time((2030, 1, 2, 3, 4, 5, 2, 2, 0))
        with mock.patch.object(time, "gmtime", return_value=utc):
            self.deploy_ok("--all")
        manifest = self.manifest()
        self.assertRegex(manifest["last_run_id"], r"^20300102-030405-[0-9a-f]{4}$")
        self.assertEqual("2030-01-02T03:04:05Z", manifest["sources"]["test/skills"]["deployed_at"])
