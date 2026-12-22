"""Claude Code subagent definitions deployed alongside the skills that declare them (agents/<name>.md)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import override
from unittest import mock

from harness import DeployerTestCase, backup_entry, install_entry, journal_line

from deployer import fsops, platform_support

# The first bytes macOS writes in an AppleDouble sidecar on a FAT, exFAT, or SMB volume, written out so the deployer is
# held to the bytes macOS writes, not to the constant it uses.
SIDECAR_BYTES = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"
# The first bytes of a .DS_Store Finder wrote, its alignment word and "Bud1", then more of its store, written out so the
# deployer is held to the bytes Finder writes, not to the constant it uses.
FINDER_BYTES = b"\x00\x00\x00\x01Bud1\x00\x00\x10\x00\x00\x00\x08\x00"


def sha256(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


class AgentDeploymentTests(DeployerTestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.content = self.make_agent("reviewer", 'Reviews one role: "quoted", colons: and #hashes stay literal.')
        self.make_skill("alpha", "Alpha", agent_deps=["reviewer"])
        self.make_config()

    @property
    def agent(self) -> Path:
        return self.claude_agents_dir / "reviewer.md"

    def test_a_skill_installs_its_agent_byte_for_byte_and_records_ownership(self) -> None:
        result = self.deploy_ok("--all")
        self.assertEqual(
            b"---\nname: reviewer\ndescription: Test agent reviewer\ntools: Read, Write\nmodel: inherit\n---\n\n"
            b'Reviews one role: "quoted", colons: and #hashes stay literal.\n',
            self.agent.read_bytes(),
        )
        self.assertEqual({"reviewer.md": {"hash": sha256(self.content)}}, self.owned("agents"))
        self.assertEqual(8, self.manifest()["manifest_version"])
        self.assertIn("reviewer.md (agent)", self.report_groups(result.output, "DEPLOYED")["INSTALLED"])
        again = self.deploy_ok("--all")
        self.assertIn("reviewer.md (agent)", self.report_groups(again.output, "DEPLOYED")["UNCHANGED"])
        dry = self.deploy_ok("--all", "--dry-run")
        self.assertIn("reviewer.md (agent)", self.report_groups(dry.output, "DRY RUN")["UNCHANGED"])

    def test_a_sidecar_macos_wrote_in_the_source_or_beside_a_deployed_file_is_neither_read_nor_deployed(self) -> None:
        # Holds on every platform: the sidecars are planted with the bytes macOS writes on a FAT, exFAT, or SMB volume,
        # beside an agent, a metadata file, a skill's folder, and a skill's file.
        for sidecar in (
            "agents/._reviewer.md",
            "deploy-meta/._alpha.json",
            "skills/._alpha",
            "skills/alpha/._SKILL.md",
        ):
            (self.source / sidecar).write_bytes(SIDECAR_BYTES)
        result = self.deploy_ok("--all")
        self.assertEqual(["alpha"], sorted(self.owned("skills")))
        self.assertEqual(["reviewer.md"], sorted(self.owned("agents")))
        self.assertNotIn("._SKILL.md", [path.name for path in (self.skills_dir / "alpha").iterdir()])
        self.assertIn("alpha", self.report_groups(result.output, "DEPLOYED")["INSTALLED"])
        # One macOS writes beside a deployed file leaves the skill unmodified.
        (self.skills_dir / "alpha" / "._SKILL.md").write_bytes(SIDECAR_BYTES)
        again = self.deploy_ok("--all")
        self.assertIn("alpha", self.report_groups(again.output, "DEPLOYED")["UNCHANGED"])

    def test_a_ds_store_finder_wrote_in_the_source_or_a_deployed_folder_is_neither_read_nor_deployed(self) -> None:
        # #4260: Finder writes a .DS_Store into each folder it opens, on any volume, and .gitignore hides it, so a
        # checkout git calls clean holds one. Planted with the bytes Finder writes, on every platform.
        for folder in ("agents", "deploy-meta", "skills", "skills/alpha"):
            (self.source / folder / ".DS_Store").write_bytes(FINDER_BYTES)
        result = self.deploy_ok("--all")
        self.assertEqual(["alpha"], sorted(self.owned("skills")))
        self.assertEqual(["reviewer.md"], sorted(self.owned("agents")))
        self.assertNotIn(".DS_Store", [path.name for path in (self.skills_dir / "alpha").iterdir()])
        self.assertIn("alpha", self.report_groups(result.output, "DEPLOYED")["INSTALLED"])
        # One Finder writes into a deployed skill's or adapter's folder, or beside the agents, leaves each unmodified.
        for folder in (self.skills_dir / "alpha", self.agents_dir / "alpha", self.claude_agents_dir):
            (folder / ".DS_Store").write_bytes(FINDER_BYTES)
        # An unchanged adapter's line folds into its skill's, and one read as modified would be skipped with its own.
        groups = self.report_groups(self.deploy_ok("--all").output, "DEPLOYED")
        self.assertEqual(["alpha", "reviewer.md (agent)"], sorted(groups["UNCHANGED"]))
        self.assertNotIn("SKIPPED", groups)

    def test_an_updated_agent_replaces_the_owned_copy(self) -> None:
        self.deploy_ok("--all")
        updated = self.make_agent("reviewer", "Reviews more carefully.")
        result = self.deploy_ok("--all")
        self.assertEqual(updated, self.agent.read_bytes())
        self.assertEqual(sha256(updated), self.owned("agents")["reviewer.md"]["hash"])
        self.assertIn("reviewer.md (agent)", self.report_groups(result.output, "DEPLOYED")["UPDATED"])

    def test_an_agent_no_selected_skill_needs_is_removed_unless_modified(self) -> None:
        self.deploy_ok("--all")
        self.assertEqual(["reviewer.md"], self.owned("skills")["alpha"]["agent_deps"])
        self.make_skill("alpha", "Alpha")  # no longer declares the agent
        result = self.deploy_ok("--all")
        self.assertFalse(self.agent.exists())
        self.assertEqual({}, self.owned("agents"))
        self.assertEqual([], self.owned("skills")["alpha"]["agent_deps"])
        self.assertIn(
            "reviewer.md (agent, no selected skill needs it)", self.report_groups(result.output, "DEPLOYED")["REMOVED"]
        )
        self.make_skill("alpha", "Alpha", agent_deps=["reviewer"])
        self.deploy_ok("--all")
        self.agent.write_bytes(self.content + b"local edit\n")
        self.make_skill("alpha", "Alpha")
        result = self.deploy_ok("--all")
        self.assertEqual(self.content + b"local edit\n", self.agent.read_bytes(), "a modified agent is kept")
        self.assertIn(
            "reviewer.md (agent, modified since last deploy)",
            self.report_groups(result.output, "DEPLOYED")["PRESERVED"],
        )

    def test_a_modified_deselected_skill_keeps_its_agent(self) -> None:
        self.make_skill("beta", "Beta")
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "local edit\n")
        result = self.deploy_ok(stdin=self.selection_number("beta") + "\n")
        groups = self.report_groups(result.output, "DEPLOYED")
        self.assertIn("alpha (modified since last deploy)", groups["PRESERVED"])
        self.assertIn("reviewer.md (agent, needed by alpha)", groups["KEPT"])
        self.assertEqual(self.content, self.agent.read_bytes())
        self.assertIn("reviewer.md", self.owned("agents"))
        self.assertEqual(["reviewer.md"], self.owned("skills")["alpha"]["agent_deps"], "carried with the skill")

    def test_an_uninstall_that_preserves_a_skill_keeps_and_reports_its_agent(self) -> None:
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "local edit\n")
        preview = self.deploy_ok("--dry-run", stdin="none\n").output
        self.assertIn("reviewer.md (agent, needed by alpha)", self.report_groups(preview, "DRY RUN")["KEEP"])
        result = self.deploy_ok(stdin="none\n")
        self.assertIn("reviewer.md (agent, needed by alpha)", self.report_groups(result.output, "DEPLOYED")["KEPT"])
        self.assertEqual(self.content, self.agent.read_bytes())
        self.assertIn("reviewer.md", self.owned("agents"))

        shutil.rmtree(self.skills_dir / "alpha")
        result = self.deploy_ok(stdin="none\n")
        self.assertIn(
            "reviewer.md (agent, no selected skill needs it)", self.report_groups(result.output, "DEPLOYED")["REMOVED"]
        )
        self.assertFalse(self.agent.exists())
        self.assertEqual({}, self.owned("agents"))

    def test_a_manifest_that_records_no_agents_for_a_skill_reads_as_none(self) -> None:
        self.deploy_ok("--all")
        data = self.manifest()
        del data["sources"]["test/skills"]["skills"]["alpha"]["agent_deps"]
        self.write_manifest(data)
        self.append(self.skills_dir / "alpha" / "SKILL.md", "local edit\n")
        preview = self.deploy_ok("--dry-run", stdin="none\n").output
        self.assertIn(
            "reviewer.md (agent, no selected skill needs it)", self.report_groups(preview, "DRY RUN")["REMOVE"]
        )
        self.deploy_ok("--all", "--force-item", "alpha")
        self.assertEqual(["reviewer.md"], self.owned("skills")["alpha"]["agent_deps"], "the next deployment records")

    def test_malformed_agent_deps_in_the_manifest_are_rejected(self) -> None:
        self.deploy_ok("--all")
        for bad in ("reviewer", "../reviewer.md", "Bad_Name.md", 7, "reviewer.md,"):
            with self.subTest(bad=bad):
                data = self.manifest()
                data["sources"]["test/skills"]["skills"]["alpha"]["agent_deps"] = [bad]
                self.write_manifest(data)
                self.deploy_fails("--all", pattern="Manifest entry is malformed: source 'test/skills' skills 'alpha'")
        data = self.manifest()
        data["sources"]["test/skills"]["skills"]["alpha"]["agent_deps"] = "reviewer.md"
        self.write_manifest(data)
        self.deploy_fails("--all", pattern="Manifest entry is malformed: source 'test/skills' skills 'alpha'")

    def test_an_unmanaged_agent_file_is_skipped_unless_forced(self) -> None:
        self.write(self.agent, "my own reviewer\n")
        result = self.deploy_ok("--all")
        self.assertEqual("my own reviewer\n", self.agent.read_text(encoding="utf-8"))
        self.assertEqual({}, self.owned("agents"))
        self.assertIn(
            "reviewer.md (agent, unmanaged and differs)", self.report_groups(result.output, "DEPLOYED")["SKIPPED"]
        )
        dry = self.deploy_ok("--all", "--dry-run")
        self.assertIn(
            "reviewer.md (agent, unmanaged and differs)", self.report_groups(dry.output, "DRY RUN")["CONFLICT"]
        )
        forced = self.deploy_ok("--all", "--force-item", "reviewer.md")
        self.assertEqual(self.content, self.agent.read_bytes())
        self.assertIn(
            "reviewer.md (agent, forced, was unmanaged, previous copy backed up)",
            self.report_groups(forced.output, "DEPLOYED")["REPLACED"],
        )
        backups = list((self.claude_agents_dir / ".backups").rglob("reviewer.md"))
        self.assertEqual(["my own reviewer\n"], [path.read_text(encoding="utf-8") for path in backups])

    def test_force_item_names_an_agent_by_its_name_as_well_as_its_file_name(self) -> None:
        self.write(self.agent, "my own reviewer\n")
        dry = self.deploy_ok("--all", "--dry-run", "--force-item", "reviewer")
        self.assertIn(
            "reviewer.md (agent, forced, was unmanaged, previous copy backed up)",
            self.report_groups(dry.output, "DRY RUN")["REPLACE"],
        )
        forced = self.deploy_ok("--all", "--force-item", "reviewer")
        self.assertEqual(self.content, self.agent.read_bytes())
        groups = self.report_groups(forced.output, "DEPLOYED")
        self.assertIn("reviewer.md (agent, forced, was unmanaged, previous copy backed up)", groups["REPLACED"])
        self.assertEqual(["alpha"], groups["INSTALLED"], "only the agent is forced")

    def test_an_unknown_force_item_is_refused_before_any_change_with_the_names_it_accepts(self) -> None:
        self.make_source_json(shared_assets={"shared.md": "owner"})
        self.make_skill("alpha", "Alpha", agent_deps=["reviewer"], shared_deps=["shared.md"])
        self.make_skill("beta", "Beta")
        self.make_shared_asset("shared.md")
        self.write(self.agent, "my own reviewer\n")
        refusal = (
            "ERROR: --force-item names 'gamma' and 'reviewer.txt', which this run does not install.\n"
            "Name one of: alpha, beta, reviewer, shared.md.\n"
        )
        forced = ("--force-item", "gamma", "--force-item", "alpha", "--force-item", "reviewer.txt")
        for arguments in (("--dry-run",), ()):
            with self.subTest(arguments=arguments):
                result = self.deploy_fails("--all", *arguments, *forced, code=2, pattern="--force-item names")
                self.assertIn(refusal, result.output)
                self.assertFalse(self.manifest_file.exists())
                self.assertFalse((self.skills_dir / "alpha").exists())
                self.assertEqual("my own reviewer\n", self.agent.read_text(encoding="utf-8"))
        nothing = self.deploy_fails("--force-item", "alpha", stdin="none\n", code=2, pattern="--force-item names")
        self.assertIn(
            "ERROR: --force-item names 'alpha', which this run does not install.\n"
            "This run installs nothing, so --force-item has nothing to replace.\n",
            nothing.output,
        )

    def test_a_byte_identical_unmanaged_agent_is_adopted(self) -> None:
        self.agent.parent.mkdir(parents=True)
        self.agent.write_bytes(self.content)
        result = self.deploy_ok("--all")
        self.assertIn("reviewer.md (agent, byte-identical)", self.report_groups(result.output, "DEPLOYED")["ADOPTED"])
        self.assertIn("reviewer.md", self.owned("agents"))

    def test_invalid_agent_sources_fail_before_any_change(self) -> None:
        cases: dict[str, tuple[Callable[[], object], str]] = {
            "unknown agent": (
                lambda: self.make_skill("alpha", "Alpha", agent_deps=["missing"]),
                "Skill 'alpha' depends on unknown agent 'missing'",
            ),
            "name mismatch": (
                lambda: self.make_agent("reviewer", declared="other"),
                "Agent 'reviewer' frontmatter name 'other' does not match its file name",
            ),
            "unreadable": (
                lambda: self.write(self.source / "agents" / "reviewer.md", "---\nname: reviewer\n"),
                "Agent 'reviewer' frontmatter cannot be read: frontmatter is not closed",
            ),
            "not markdown": (
                lambda: self.write(self.source / "agents" / "notes.txt", "x\n"),
                "agents may contain only <name>.md agent definitions",
            ),
            # A .DS_Store is Finder's only by its content, never by its name alone.
            "a .DS_Store Finder did not write": (
                lambda: self.write(self.source / "agents" / ".DS_Store", "my notes\n"),
                "agents may contain only <name>.md agent definitions",
            ),
            "bad name": (lambda: self.make_agent("Bad_Name"), "Agent name 'Bad_Name' does not match naming grammar"),
        }
        for name, (break_source, message) in cases.items():
            with self.subTest(name):
                break_source()
                self.deploy_fails("--all", pattern=message)
                self.assertFalse(self.agent.exists())
                self.assertFalse(self.manifest_file.exists())
                # Restore a valid source for the next case.
                for extra in (self.source / "agents").iterdir():
                    extra.unlink()
                self.make_agent("reviewer")
                self.make_skill("alpha", "Alpha", agent_deps=["reviewer"])

    def test_an_agent_naming_a_path_or_configured_variable_is_refused_with_its_token_left_unexpanded(self) -> None:
        # The skill renders each variable, so a value is there to substitute; the agent takes the interpreter alone.
        python = platform_support.PYTHON
        for token in ("HOME", "SOURCE_ROOT", "REPOS_ROOT"):
            with self.subTest(token=token):
                self.make_skill("alpha", f'Alpha in "{{{{{token}}}}}"', [token], agent_deps=["reviewer"])
                self.make_agent("reviewer", f'Run {{{{PYTHON}}}} "{{{{{token}}}}}/guard.py" first.')
                self.deploy_fails(
                    "--all",
                    pattern=re.escape(
                        "ERROR: Unexpanded tokens found in staged output:\n"
                        f'.claude-agents/reviewer.md:8:Run {python} "{{{{{token}}}}}/guard.py" first.\n'
                    ),
                )
                self.assertFalse(self.agent.exists())
                self.assertFalse((self.skills_dir / "alpha").exists())
                self.assertFalse(self.manifest_file.exists())

    def test_a_failed_agent_install_rolls_back_the_whole_run(self) -> None:
        self.deploy_ok("--all")
        self.make_skill("alpha", "Alpha updated", agent_deps=["reviewer"])
        updated = self.make_agent("reviewer", "Reviews more carefully.")
        real_move = fsops.move

        def failing_move(source: Path, destination: Path) -> None:
            if destination == self.agent and "staging" in source.parts:
                raise OSError("synthetic agent install failure")
            real_move(source, destination)

        with mock.patch("deployer.fsops.move", side_effect=failing_move):
            result = self.deploy_fails("--all", pattern="reconciling the current journal")
        self.assertIn("synthetic agent install failure", result.output)
        self.assertEqual(self.content, self.agent.read_bytes(), "the previous agent is restored")
        self.assertNotEqual(updated, self.agent.read_bytes())
        self.assertIn("Alpha\n", self.skill_text("alpha"))
        self.assertNotIn("updated", self.skill_text("alpha"))
        self.assertFalse((self.claude_agents_dir / "reviewer.md.deploying-bak").exists())
        self.assertEqual(sha256(self.content), self.owned("agents")["reviewer.md"]["hash"])

    def test_an_uncommitted_agent_journal_rolls_back_on_the_next_run(self) -> None:
        self.deploy_ok("--all")
        self.agent.rename(self.claude_agents_dir / "reviewer.md.deploying-bak")
        self.write(self.agent, "half-installed\n")
        run = self.home / ".claude" / "deployer" / "staging" / "20260101-000000-agent"
        lines = [
            backup_entry("reviewer.md", sha256(self.content), root="claude-agents"),
            install_entry("reviewer.md", sha256(b"half-installed\n"), root="claude-agents"),
        ]
        self.write(run / "journal.jsonl", "".join(journal_line(line) for line in lines))
        result = self.deploy_ok("--all")
        self.assertIn("Recovering uncommitted run 20260101-000000-agent (rolling back)...", result.output)
        self.assertEqual(self.content, self.agent.read_bytes())
        self.assertFalse((self.claude_agents_dir / "reviewer.md.deploying-bak").exists())

    def test_a_version_6_manifest_is_upgraded_and_older_deployers_are_locked_out(self) -> None:
        self.make_skill("alpha", "Alpha")
        self.deploy_ok("--all")
        data = self.manifest()
        data["manifest_version"] = 6
        del data["sources"]["test/skills"]["agents"]
        self.write_manifest(data)
        self.make_skill("alpha", "Alpha", agent_deps=["reviewer"])
        self.deploy_ok("--all")
        self.assertEqual(8, self.manifest()["manifest_version"], "saved as 8, which older deployers refuse")
        self.assertIn("reviewer.md", self.owned("agents"))

    def test_another_source_cannot_take_over_an_owned_agent(self) -> None:
        self.deploy_ok("--all")
        other = self.snapshot_source("other")
        document = json.loads((other / "source.json").read_text(encoding="utf-8"))
        document["id"] = "other/skills"
        (other / "source.json").write_text(json.dumps(document), encoding="utf-8")
        (other / "deploy-meta" / "alpha.json").rename(other / "deploy-meta" / "beta.json")
        (other / "skills" / "alpha").rename(other / "skills" / "beta")
        skill = other / "skills" / "beta" / "SKILL.md"
        skill.write_bytes(skill.read_bytes().replace(b"name: alpha", b"name: beta"))
        self.make_config("other/skills")
        self.deploy_fails("--all", source=other, pattern="Agent 'reviewer.md' is owned by source 'test/skills'")
        self.assertEqual(self.content, self.agent.read_bytes())

    def test_malformed_agent_ownership_in_the_manifest_is_rejected(self) -> None:
        self.deploy_ok("--all")
        for bad in ("reviewer", "../reviewer.md", "Bad_Name.md"):
            with self.subTest(bad=bad):
                data = self.manifest()
                data["sources"]["test/skills"]["agents"] = {bad: {"hash": sha256(self.content)}}
                self.write_manifest(data)
                self.deploy_fails("--all", pattern="Manifest entry is malformed")
