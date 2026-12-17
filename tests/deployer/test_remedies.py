"""Every refusal a user can meet ends with the step to take; these tests pin each one's wording."""

from __future__ import annotations

import json
import re
import sys
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import process_identity
from harness import (
    CHECKING_STEP,
    DEPLOY_COMMAND,
    FAILS_PARTWAY,
    REPOSITORY_ROOT,
    SEE_RECOVERY_FAILED,
    TAKES_THE_LOCK,
    ZERO_HASH,
    DeployerTestCase,
    assert_refusal,
    backup_entry,
    contended_lock,
    failing_lock_metadata_write,
    forward,
    install_entry,
    journal_line,
    make_directory_link,
    manual_steps,
    probe_returning,
)

from deployer import config, errors, fsops, journal, manifest, pipeline, platform_support
from deployer.errors import DeployError
from deployer.paths import Paths
from deployer.recovery_io import DISK

NAME_RULES = (
    "Rename it with only lowercase letters, digits, and hyphens, no leading, trailing, or consecutive hyphens, at most "
    "64 characters, not a Windows device name such as con or nul, and, for a skill, without the reserved words "
    'anthropic or claude; see "Files" in docs/adding-a-skill.md.'
)
RESET = f"Run '{DEPLOY_COMMAND} configure --reset' to write a new configuration for this source."
SEE_OWNERSHIP = 'See "Ownership held by another source" in docs/recovery.md.'
SEE_BACKUPS = 'See "Backups" in docs/recovery.md.'
SEE_LOCK = 'See "The deployment lock" in docs/recovery.md.'


class RemedyTestCase(DeployerTestCase):
    def fixture(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha content")
        self.make_config()


class SourceRemedyTests(RemedyTestCase):
    def test_an_unsafe_shared_asset_name_states_the_file_name_rules(self) -> None:
        self.make_source_json(shared_assets={".hidden.md": "owner"})
        self.make_skill("alpha", "Test", shared_deps=[".hidden.md"])
        self.make_config()
        result = self.deploy_fails("--all", pattern="starts with dot")
        self.assert_refusal(
            result.output,
            "ERROR: shared asset name '.hidden.md' starts with dot",
            "Rename it to one file name of letters, digits, dots, hyphens, underscores, and spaces that does not start "
            "with a dot, end in a dot or a space, or name a Windows device such as con, and that neither ends in "
            "'.deploying-bak' nor contains '.tmp.'; see \"Shared assets\" in docs/adding-a-skill.md.",
        )

    def test_each_metadata_refusal_names_the_change_to_make_in_the_skills_metadata(self) -> None:
        self.fixture()
        for metadata, required, message, step in (
            (
                {"opt_in": True, "selectable": False},
                [],
                "ERROR: Skill 'alpha' is opt-in but not selectable; only menu items can be opt-in",
                'Set selectable to true or opt_in to false in deploy-meta/alpha.json; see "Opt-in skills and '
                'bundles" in docs/adding-a-skill.md.',
            ),
            (
                {},
                ["GH_ORG"],
                "ERROR: Skill 'alpha' requires unknown variable 'GH_ORG'",
                "Remove it from required_vars in deploy-meta/alpha.json, or declare it in deployer/config.py; see "
                '"Template values" in docs/adding-a-skill.md.',
            ),
            (
                {"tools": ["jq"]},
                [],
                "ERROR: Skill 'alpha' declares unknown tool 'jq' (known tools: copilot, dotnet, dotnet-format, gh, "
                "pdftotext)",
                "Name a known tool in deploy-meta/alpha.json, or add this one to deployer/tools.py; see "
                '"Commands skills may run" in docs/adding-a-skill.md.',
            ),
            (
                {"tools": ["gh"], "optional_tools": ["gh"]},
                [],
                "ERROR: Skill 'alpha' declares tool 'gh' both required and optional",
                'Keep it in tools or in optional_tools in deploy-meta/alpha.json, not both; see "Metadata" in '
                "docs/adding-a-skill.md.",
            ),
        ):
            with self.subTest(message=message):
                self.make_skill("alpha", "Test", required)
                self.write(
                    self.source / "deploy-meta" / "alpha.json",
                    json.dumps({"required_vars": required, **metadata}),
                )
                result = self.deploy_fails("--all", pattern=re.escape(message))
                self.assert_refusal(result.output, message, step)

    def test_a_selection_it_cannot_read_states_what_to_enter(self) -> None:
        self.fixture()
        step = "Run it again and enter numbers from 1 to 1 separated by spaces, 'all', or 'none'."
        for answer, message in (("x", "ERROR: Invalid selection 'x'"), ("9", "ERROR: Selection '9' is out of range")):
            with self.subTest(answer=answer):
                result = self.deploy_fails(stdin=f"{answer}\n", pattern=re.escape(message))
                self.assert_refusal(result.output, message, step)

    def test_every_invalid_name_states_the_naming_rules(self) -> None:
        self.make_config()
        for name, message in (
            ("Alpha", "ERROR: Skill name 'Alpha' does not match naming grammar"),
            ("alpha--beta", "ERROR: Skill name 'alpha--beta' does not match naming grammar"),
            ("a" * 65, f"ERROR: Skill name '{'a' * 65}' exceeds 64 characters"),
            ("con", "ERROR: Skill name 'con' is a Windows reserved name"),
            (
                "claude-helper",
                "ERROR: Skill name 'claude-helper' contains the reserved word 'claude', "
                "which the Agent Skills frontmatter rules forbid",
            ),
            (
                "my-anthropic-tools",
                "ERROR: Skill name 'my-anthropic-tools' contains the reserved word 'anthropic', "
                "which the Agent Skills frontmatter rules forbid",
            ),
        ):
            with self.subTest(name=name):
                self.make_source_json()
                self.make_skill(name, "Test")
                self.assert_refusal(self.deploy_fails("--all", pattern=re.escape(message)).output, message, NAME_RULES)
                self.remove_skill(name)
        self.make_skill("alpha", "Test")
        self.make_source_json(bundles={"Bad_Name": {"members": ["alpha"]}})
        result = self.deploy_fails("--all", pattern="Bundle name")
        self.assert_refusal(result.output, "ERROR: Bundle name 'Bad_Name' is invalid", NAME_RULES)
        self.make_source_json()
        self.make_agent("Bad_Name")
        result = self.deploy_fails("--all", pattern="Agent name")
        self.assert_refusal(result.output, "ERROR: Agent name 'Bad_Name' does not match naming grammar", NAME_RULES)

    def test_invalid_metadata_shape_states_the_expected_keys(self) -> None:
        self.fixture()
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"required_vars": "HOME"}))
        result = self.deploy_fails("--all", pattern="invalid metadata shape")
        self.assert_refusal(
            result.output,
            "ERROR: deploy-meta/alpha.json has an invalid metadata shape",
            "It must be a JSON object whose required_vars, shared_deps, skill_deps, tools, optional_tools, and "
            "agent_deps, where present, are lists of strings, whose selectable and opt_in, where present, are "
            "true or false, and whose runtime_support, where present, declares each runtime. "
            "docs/adding-a-skill.md describes each key.",
        )

    def test_a_malformed_runtime_support_states_its_shape(self) -> None:
        self.fixture()
        self.write(
            self.source / "deploy-meta" / "alpha.json",
            json.dumps({"runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "most"}}),
        )
        result = self.deploy_fails("--all", pattern="runtime_support")
        self.assert_refusal(
            result.output,
            'ERROR: deploy-meta/alpha.json: copilot-cli must be "full" or an object with level, needs, and reason',
            "runtime_support, where present, must name each of claude-code, codex, and copilot-cli once: either "
            '"full", or an object {"level": "partial" or "none", "needs": [capabilities], "reason": "<one line>"}, '
            "where a partial names at least one need. Known capabilities: agent-delegation, workflow, "
            'fail-closed-agent-hooks, user-only-start, sandbox-network. See "Metadata" in docs/adding-a-skill.md.',
        )


class UnreadableFileTests(RemedyTestCase):
    """A file the deployer cannot read is reported as unreadable, with its path and the reason, never as malformed."""

    CHECK_THE_PATH = "Check that the path exists and that you can read it, then retry."
    DEBUG_HINT = "Rerun with --debug to see the traceback."

    def assert_unreadable(self, path: Path, message: str, remedy: str, malformed: str) -> None:
        with self.unreadable(path):
            result = self.deploy("--all", "--dry-run")
        self.assertEqual(1, result.code, result.output)
        self.assert_refusal(
            result.output, f"ERROR: {message}: {forward(path)}: Permission denied", remedy, self.DEBUG_HINT
        )
        self.assertNotIn(malformed, result.output)

    def test_an_unreadable_manifest_is_not_reported_as_malformed(self) -> None:
        self.fixture()
        self.deploy_ok("--all")
        self.assert_unreadable(
            self.manifest_file, "Could not read the manifest", self.CHECK_THE_PATH, "Manifest is malformed"
        )

    def test_an_unreadable_source_json_is_not_reported_as_an_invalid_source_id(self) -> None:
        self.fixture()
        self.assert_unreadable(
            self.source / "source.json", "Could not read source.json", self.CHECK_THE_PATH, "Invalid source ID"
        )

    def test_unreadable_metadata_is_not_reported_as_an_invalid_shape(self) -> None:
        self.fixture()
        self.assert_unreadable(
            self.source / "deploy-meta" / "alpha.json",
            "Could not read the skill source",
            "Check that this checkout is complete and that you can read it, then retry.",
            "invalid metadata shape",
        )


class ManifestRemedyTests(RemedyTestCase):
    """'A state file that does not read' in docs/recovery.md: a manifest the deployer cannot trust is refused by name,
    with the step that puts it right, and its path in the forward-slash form."""

    PUT_BACK = "Put back a copy you trust, or move it out of the skills folder and rerun with --dry-run."
    SEE_STATE_FILE = 'See "A state file that does not read" in docs/recovery.md.'
    NEWER = (
        "Update this checkout with 'git pull --ff-only origin main', or deploy from the checkout that wrote the "
        "manifest."
    )

    def deployed(self) -> dict[str, Any]:
        self.fixture()
        self.deploy_ok("--all")
        return self.manifest()

    def assert_refused(self, data: dict[str, Any], message: str, *remedy: str) -> None:
        self.write_manifest(data)
        result = self.deploy_fails("--all", "--dry-run", pattern=re.escape(message))
        self.assert_refusal(result.output, message, *(remedy or (self.PUT_BACK, self.SEE_STATE_FILE)))

    def test_a_malformed_manifest_names_its_path_with_forward_slashes(self) -> None:
        self.fixture()
        self.write(self.manifest_file, "[]\n")
        result = self.deploy_fails("--all", "--dry-run", pattern="Manifest is malformed")
        self.assert_refusal(
            result.output, f"ERROR: Manifest is malformed: {forward(self.manifest_file)}", self.PUT_BACK
        )

    def test_each_malformed_field_names_the_step_to_take(self) -> None:
        source = "test/skills"

        def entry(data: dict[str, Any]) -> dict[str, Any]:
            found: dict[str, Any] = data["sources"][source]
            return found

        cases: list[tuple[Callable[[dict[str, Any]], None], str]] = [
            (
                lambda data: data.update(last_run_id="../run"),
                f"ERROR: Manifest last_run_id is malformed: {forward(self.manifest_file)}",
            ),
            (lambda data: data["sources"].update({"Bad ID": {}}), "ERROR: Manifest source ID is malformed: 'Bad ID'"),
            (lambda data: data["sources"].update({source: []}), f"ERROR: Manifest source '{source}' is malformed"),
            (
                lambda data: entry(data).update(source_commit="zz"),
                f"ERROR: Manifest source '{source}' source_commit is malformed",
            ),
            (
                lambda data: entry(data).update(source_ref="main"),
                f"ERROR: Manifest source '{source}' source_ref is malformed",
            ),
            (
                lambda data: entry(data).update(source_dir=5),
                f"ERROR: Manifest source '{source}' source_dir is malformed",
            ),
            (
                lambda data: entry(data).update(source_dir=""),
                f"ERROR: Manifest source '{source}' source_dir is malformed",
            ),
            (lambda data: entry(data).update(requested_skills=[1]), "ERROR: Manifest selection fields are malformed"),
            (
                lambda data: entry(data).update(requested_bundle_members=[]),
                "ERROR: Manifest selection fields are malformed",
            ),
            (lambda data: entry(data).update(skills=[]), "ERROR: Manifest selection fields are malformed"),
            (
                lambda data: entry(data)["skills"]["alpha"].update(hash="sha256:x"),
                f"ERROR: Manifest entry is malformed: source '{source}' skills 'alpha'",
            ),
            (lambda data: data.update(manifest_version=1), "ERROR: Manifest has unsupported schema version '1'"),
            (
                lambda data: data["sources"].update({"other/skills": {"skills": entry(data)["skills"]}}),
                f"ERROR: Skill 'alpha' is owned by both '{source}' and 'other/skills' in manifest",
            ),
            (
                lambda data: entry(data).update(shared={"alpha": {"hash": ZERO_HASH}}),
                f"ERROR: Destination name 'alpha' is owned as a skill by '{source}' "
                f"and as a shared asset by '{source}' in manifest",
            ),
        ]
        original = self.deployed()
        for change, message in cases:
            with self.subTest(message=message):
                data = json.loads(json.dumps(original))
                change(data)
                self.assert_refused(data, message)

    def test_a_manifest_a_newer_deployer_wrote_names_updating_the_checkout(self) -> None:
        data = self.deployed()
        data["manifest_version"] = 999
        supported = self.manifest()["manifest_version"]
        message = f"ERROR: Manifest schema version '999' is newer than supported version {supported}"
        self.assert_refused(data, message, self.NEWER)


class ConfigurationRemedyTests(RemedyTestCase):
    def test_a_missing_config_names_its_path_with_forward_slashes_and_configure(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        result = self.deploy_fails("--all", pattern="No config found")
        self.assert_refusal(
            result.output,
            f"ERROR: No config found at {forward(self.config_file())}",
            f"Run '{DEPLOY_COMMAND} configure' first.",
        )

    def test_source_id_mismatch_names_configure_reset_which_clears_it(self) -> None:
        self.make_source_json("real/source")
        self.make_skill("alpha", "Test")
        self.repos.mkdir()
        self.write(self.config_file("real/source"), f"_source_id=wrong/source\nREPOS_ROOT={forward(self.repos)}\n")
        message = "ERROR: Config _source_id (wrong/source) does not match source.json (real/source)"
        self.assert_refusal(self.deploy_fails("--all", pattern="does not match source.json").output, message, RESET)
        # configure reads the same file, so only the remedy's --reset gets past it.
        self.assert_refusal(self.configure().output, message, RESET)
        self.assertEqual(0, self.configure("--reset", stdin=f"{forward(self.repos)}\n\n\n\n\n").code)
        self.deploy_ok("--all")

    def test_unrecognized_key_names_configure_which_drops_it(self) -> None:
        self.fixture()
        self.make_config(extra="GH_ORG=someone\n")
        result = self.deploy_fails("--all", pattern="not a recognized variable")
        self.assert_refusal(
            result.output,
            "ERROR: Config key GH_ORG is not a recognized variable",
            f"Run '{DEPLOY_COMMAND} configure' to drop it.",
        )
        self.assertNotIn(RESET, result.output)

    def test_a_config_file_that_is_not_utf8_names_configure_reset(self) -> None:
        # "Configuration that no longer reads" in docs/recovery.md: the deployment stops, names the problem, and
        # configure --reset starts from an empty file.
        self.fixture()
        self.config_file().write_bytes(b"_source_id=test/skills\nREPOS_ROOT=\xff\n")
        result = self.deploy_fails("--all", pattern="not valid UTF-8")
        self.assert_refusal(
            result.output, f"ERROR: Config file is not valid UTF-8: {forward(self.config_file())}", RESET
        )

    def canonical_directory_of_repos(self, canonical: Exception | str) -> mock._patch[mock.MagicMock | mock.AsyncMock]:
        """Make the configured REPOS_ROOT canonicalize to canonical, or fail with it, leaving every other path alone."""
        real = platform_support.canonical_directory

        def canonicalize(path: str) -> str:
            if platform_support.normalize(path) != forward(self.repos):
                return real(path)
            if isinstance(canonical, Exception):
                raise canonical
            return canonical

        return mock.patch.object(platform_support, "canonical_directory", side_effect=canonicalize)

    def test_a_directory_that_cannot_be_canonicalized_names_configure(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test {{REPOS_ROOT}}", ["REPOS_ROOT"])
        self.make_config()
        with self.canonical_directory_of_repos(PermissionError(13, "Permission denied")):
            result = self.deploy_fails("--all", pattern="cannot be canonicalized")
        self.assert_refusal(
            result.output,
            # The reason the operating system gave follows the path.
            f"ERROR: REPOS_ROOT cannot be canonicalized: {forward(self.repos)}: Permission denied",
            f"Run '{DEPLOY_COMMAND} configure' to change it.",
        )

    def test_a_directory_that_resolves_to_a_filesystem_root_names_configure(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test {{REPOS_ROOT}}", ["REPOS_ROOT"])
        self.make_config()
        root = "C:/" if platform_support.WINDOWS else "/"
        with self.canonical_directory_of_repos(root):
            result = self.deploy_fails("--all", pattern="resolves to filesystem root")
        self.assert_refusal(
            result.output,
            f"ERROR: REPOS_ROOT resolves to filesystem root: {root}",
            f"Run '{DEPLOY_COMMAND} configure' to change it.",
        )

    def test_invalid_directory_names_configure(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test {{REPOS_ROOT}}", ["REPOS_ROOT"])
        root = "C:/" if platform_support.WINDOWS else "/"
        self.write(self.config_file(), f"_source_id=test/skills\nREPOS_ROOT={root}\n")
        result = self.deploy_fails("--all", pattern="must not be a filesystem root")
        self.assert_refusal(
            result.output,
            f"ERROR: REPOS_ROOT must not be a filesystem root (got: {root})",
            f"Run '{DEPLOY_COMMAND} configure' to change it.",
        )


class RefusalStepTests(RemedyTestCase):
    """Refusals that ended at their ERROR line until each was given its step, one test each, pinned against its own
    literal; tests/validation/refusal_steps.py refuses a new one."""

    def test_a_config_line_with_crlf_says_to_convert_its_line_endings(self) -> None:
        self.fixture()
        self.config_file().write_bytes(f"_source_id=test/skills\r\nREPOS_ROOT={forward(self.repos)}\n".encode())
        result = self.deploy_fails("--all", pattern="contains a carriage return")
        self.assert_refusal(
            result.output,
            "ERROR: Config line 1 contains a carriage return.",
            "Convert the file's line endings to LF.",
            RESET,
        )

    def test_a_config_line_with_a_lone_cr_is_refused_on_the_line_it_ends(self) -> None:
        # A lone CR stays in the line it ends, so the line an editor shows ending with it is refused, before the next.
        self.fixture()
        self.config_file().write_bytes(f"_source_id=test/skills\rREPOS_ROOT={forward(self.repos)}\n".encode())
        result = self.deploy_fails("--all", pattern="contains a carriage return")
        self.assert_refusal(
            result.output,
            "ERROR: Config line 1 contains a carriage return.",
            "Convert the file's line endings to LF.",
            RESET,
        )

    def test_a_configure_answer_the_configuration_refuses_says_to_answer_again(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        missing = self.root / "missing"
        result = self.configure(stdin=f"{forward(missing)}\n\n\n\n\n")
        self.assertEqual(1, result.code, result.output)
        self.assert_refusal(
            result.output,
            f"ERROR: REPOS_ROOT directory does not exist: {forward(missing)}",
            f"Run '{DEPLOY_COMMAND} configure' again and give that value another answer; nothing was saved.",
        )

    def test_a_canary_home_whose_path_a_configured_value_refuses_says_to_choose_another(self) -> None:
        home = self.root / "canary+home"
        with self.assertRaises(DeployError) as raised:
            config.canary("test/skills", home, self.source)
        assert_refusal(
            raised.exception.lines,
            f"ERROR: Config key REPOS_ROOT contains disallowed character '+' at position {forward(home).index('+')}",
            "Choose another --canary-home under the temporary directory, then retry.",
        )

    def test_a_command_given_to_a_deployment_says_how_to_run_it(self) -> None:
        self.fixture()
        result = self.run_command(lambda: pipeline.run(["check"], self.paths))
        self.assertEqual(2, result.code, result.output)
        self.assert_refusal(
            result.output, "ERROR: 'check' is a command, not a deployment.", f"Run it as '{DEPLOY_COMMAND} check'."
        )

    def test_a_deployment_path_component_that_is_a_file_says_to_move_it_aside(self) -> None:
        self.fixture()
        self.write(self.home / ".agents", "not a folder")
        result = self.deploy_fails("--all", pattern="is not a directory")
        self.assert_refusal(
            result.output,
            f"ERROR: Deployment path component is not a directory: {forward(self.home / '.agents')}",
            "Move it aside after checking it, so the deployer can make the folder there, then retry.",
        )

    def test_each_source_refusal_names_the_change_to_make(self) -> None:
        def opt_in_member() -> None:
            self.make_skill("alpha", "Test", opt_in=True)
            self.make_source_json(bundles={"pack": {"members": ["alpha"]}})

        cases: tuple[tuple[Callable[[], object], str, str], ...] = (
            (
                opt_in_member,
                "ERROR: Skill 'alpha' is opt-in but belongs to bundle 'pack'",
                'Set opt_in to false in deploy-meta/alpha.json and mark the bundle opt-in instead; see "Opt-in '
                'skills and bundles" in docs/adding-a-skill.md.',
            ),
            (
                lambda: self.make_skill("alpha", "Test", skill_deps=["ghost"]),
                "ERROR: Skill 'alpha' depends on unknown skill 'ghost'",
                "Remove 'ghost' from skill_deps in deploy-meta/alpha.json, or add the skill; see \"Metadata\" in "
                "docs/adding-a-skill.md.",
            ),
            (
                lambda: self.make_skill("alpha", "Test", agent_deps=["ghost"]),
                "ERROR: Skill 'alpha' depends on unknown agent 'ghost'",
                "Add agents/ghost.md, or remove 'ghost' from agent_deps in deploy-meta/alpha.json; see \"Subagent "
                'definitions" in docs/adding-a-skill.md.',
            ),
            (
                lambda: self.make_source_json(renamed={"alpha": "alpha"}),
                "ERROR: source.json renames 'alpha', which is still a skill or bundle of this source",
                "Remove 'alpha' from renamed in source.json, or finish the rename; see \"Renaming a skill\" in "
                "docs/adding-a-skill.md.",
            ),
            (
                lambda: self.make_skill("alpha", "Fence fixture\n\n```bash\necho open"),
                "ERROR: Unclosed Bash code fence in alpha/SKILL.md",
                "Close the fence with the characters that open it, then retry.",
            ),
        )
        for arrange, message, step in cases:
            with self.subTest(message=message):
                self.fixture()
                arrange()
                result = self.deploy_fails("--all", pattern=re.escape(message))
                self.assert_refusal(result.output, message, step)

    def test_at_outside_a_git_checkout_says_to_run_it_from_a_clone(self) -> None:
        self.fixture()
        result = self.deploy_fails("--all", "--at", "main", pattern="needs a Git checkout")
        self.assert_refusal(
            result.output,
            f"ERROR: --at needs a Git checkout, and {forward(self.source)} is not one.",
            'Run --at from a Git clone of the source. See "Deploying an earlier commit" in docs/recovery.md.',
        )


class OwnershipRemedyTests(RemedyTestCase):
    def test_item_owned_by_another_source_names_migrate_from_which_takes_it_over(self) -> None:
        self.make_source_json("test/source-a")
        self.make_skill("alpha", "Source A skill")
        self.make_config("test/source-a")
        source_a = self.snapshot_source("source-a")
        self.make_source_json("test/source-b")
        self.make_skill("alpha", "Source B skill")
        self.make_config("test/source-b")
        self.deploy_from(source_a, "--all")
        result = self.deploy_fails("--all", pattern="is owned by source")
        self.assert_refusal(
            result.output,
            "ERROR: Skill 'alpha' is owned by source 'test/source-a'.",
            f"To take it over, run '{DEPLOY_COMMAND} --migrate-from test/source-a', then rerun this deployment.",
            SEE_OWNERSHIP,
        )
        self.deploy_ok("--migrate-from", "test/source-a")
        self.deploy_ok("--all")
        self.assertIn("Source B skill", self.skill_text("alpha"))

    def test_name_deployed_as_two_kinds_names_rename_or_deselect(self) -> None:
        self.make_source_json("test/source-a")
        self.make_skill("alpha", "Source A skill")
        self.make_config("test/source-a")
        source_a = self.snapshot_source("source-a")
        self.remove_skill("alpha")
        self.make_source_json("test/source-b", shared_assets={"alpha": "owner"})
        self.make_shared_asset("alpha", "Source B shared asset")
        self.make_skill("beta", "Source B skill", shared_deps=["alpha"])
        self.make_config("test/source-b")
        self.deploy_from(source_a, "--all")
        result = self.deploy_fails("--all", pattern="collides with")
        self.assert_refusal(
            result.output,
            "ERROR: Shared asset 'alpha' collides with a skill owned by source 'test/source-a'.",
            "One name cannot be deployed as two kinds. Rename it in one source, or stop deploying it from "
            "'test/source-a'.",
            SEE_OWNERSHIP,
        )

    def test_migration_refusals_name_their_remedy(self) -> None:
        self.make_source_json("new/source")
        self.make_skill("alpha", "Alpha")
        self.make_config("new/source")
        result = self.deploy_fails("--migrate-from", "old/source", pattern="without an existing manifest")
        self.assert_refusal(
            result.output,
            "ERROR: Cannot migrate without an existing manifest.",
            "Nothing is deployed in this home, so there is nothing to take over: deploy without --migrate-from.",
        )
        self.deploy_ok("--all")
        result = self.deploy_fails("--migrate-from", "old/source", pattern="is not present in the manifest")
        self.assert_refusal(
            result.output,
            "ERROR: Migration source 'old/source' is not present in the manifest.",
            f'Name a source ID listed under "sources" in {forward(self.manifest_file)}.',
        )
        data = self.manifest()
        data["sources"]["old/source"] = {"skills": {"beta": {"hash": ZERO_HASH, "skill_deps": []}}}
        self.make_skill("beta", "Beta")
        self.write_manifest(data)
        result = self.deploy_fails("--migrate-from", "old/source", pattern="destination is missing")
        self.assert_refusal(
            result.output,
            "ERROR: Cannot migrate 'beta': destination is missing.",
            "Restore the copy the old source deployed, for example by deploying from that source again, "
            "then rerun --migrate-from.",
            SEE_OWNERSHIP,
        )
        # A file in the skill folder's place is named as the wrong kind, never as missing.
        (self.skills_dir / "beta").write_text("", encoding="utf-8")
        result = self.deploy_fails("--migrate-from", "old/source", pattern="destination is not a directory")
        self.assert_refusal(
            result.output,
            "ERROR: Cannot migrate 'beta': destination is not a directory.",
            "Restore the copy the old source deployed, for example by deploying from that source again, "
            "then rerun --migrate-from.",
            SEE_OWNERSHIP,
        )
        if sys.platform != "win32":  # a symbolic link needs a privilege on Windows
            # A link to nothing in the skill folder's place is missing, since nothing can be read through it.
            (self.skills_dir / "beta").unlink()
            (self.skills_dir / "beta").symlink_to(self.root / "nowhere", target_is_directory=True)
            result = self.deploy_fails("--migrate-from", "old/source", pattern="destination is missing")
            self.assert_refusal(
                result.output,
                "ERROR: Cannot migrate 'beta': destination is missing.",
                "Restore the copy the old source deployed, for example by deploying from that source again, "
                "then rerun --migrate-from.",
                SEE_OWNERSHIP,
            )

    def test_migrating_a_shared_asset_whose_owner_file_the_source_lacks_is_refused(self) -> None:
        self.make_source_json("old/source", shared_assets={"guide.md": "owner"})
        self.make_shared_asset("guide.md")
        self.make_skill("alpha", "Alpha", shared_deps=["guide.md"])
        self.make_config("old/source")
        self.deploy_ok("--all")
        self.make_source_json("new/source", shared_assets={"guide.md": "owner"})
        self.make_config("new/source")
        (self.source / "skills" / "guide.md").unlink()
        result = self.deploy_fails("--migrate-from", "old/source", pattern="source owner file is missing")
        self.assert_refusal(
            result.output,
            "ERROR: Cannot migrate shared asset 'guide.md': source owner file is missing.",
            "Put back skills/guide.md in this checkout, or remove 'guide.md' from source.json's shared_assets, then "
            "rerun --migrate-from.",
        )


class RecoveryRemedyTests(RemedyTestCase):
    def test_failed_rollback_says_what_to_put_back_and_where(self) -> None:
        self.fixture()
        # A first deployment saves the empty manifest before its journal.
        self.write_manifest(dict(manifest.empty(self.manifest_file).data))
        run = self.staging_run("20260101-000000-gone")
        self.write(run / "journal.jsonl", journal_line(backup_entry("alpha", ZERO_HASH)))
        result = self.deploy_fails("--all", pattern="Recovery failed")
        self.assert_refusal(
            result.output,
            f"  ERROR: Recovery has unreconciled entries. Journal retained at: {forward(run / 'journal.jsonl')}",
            # Pinned against a literal: the first step a user reads.
            "  Run 20260101-000000-gone was not committed to the manifest, so put back the copies it replaced. "
            "A replaced copy sits beside its item as <name>.deploying-bak; a retained backup is under "
            ".backups/20260101-000000-gone/ in the same root. A copy the deployer was checking before deleting it "
            "sits beside its item as .<name>.deploying-chk: compare it with the item, keep whichever copy you want, "
            "and move the other out of the root.",
            f"  When no .deploying-bak or .deploying-chk remains, delete {forward(run)} and rerun with --dry-run. "
            f"{SEE_RECOVERY_FAILED}",
        )
        self.assert_refusal(
            result.output,
            "ERROR: Recovery failed, so this deployment stopped before deploying anything.",
            f"Reconcile the run named above by hand, then rerun with --dry-run. {SEE_RECOVERY_FAILED}",
        )

    def test_failed_completion_says_to_keep_what_the_committed_run_installed(self) -> None:
        self.fixture()
        self.deploy_ok("--all")
        data = self.manifest()
        data["last_run_id"] = "20260101-000000-done"
        self.write_manifest(data)
        run = self.staging_run("20260101-000000-done")
        self.write(run / "journal.jsonl", journal_line(install_entry("ghost", ZERO_HASH)))
        result = self.deploy_fails("--all", pattern="Installed destination missing for ghost")
        self.assert_refusal(
            result.output,
            f"  ERROR: Recovery has unreconciled entries. Journal retained at: {forward(run / 'journal.jsonl')}",
            # Pinned against a literal: the first step a user reads.
            "  Run 20260101-000000-done was committed to the manifest, so keep the copies it installed. "
            "A replaced copy sits beside its item as <name>.deploying-bak; a retained backup is under "
            f".backups/20260101-000000-done/ in the same root. {CHECKING_STEP}",
            manual_steps(run, committed=True)[1],
        )

    def test_malformed_journal_gives_the_same_steps(self) -> None:
        self.fixture()
        self.write_manifest(dict(manifest.empty(self.manifest_file).data))
        run = self.staging_run("20260101-000000-bad1")
        self.write(run / "journal.jsonl", '{"op":"backup"\n')
        result = self.deploy_fails("--all", pattern="Malformed journal entry")
        self.assert_refusal(
            result.output,
            f"  ERROR: Journal validation failed. Retaining {forward(run / 'journal.jsonl')} for manual inspection.",
            *manual_steps(run, committed=False),
        )

    def test_failed_immediate_recovery_says_the_next_run_retries(self) -> None:
        self.fixture()
        with (
            mock.patch("deployer.pipeline._deploy", side_effect=DeployError("ERROR: synthetic failure")),
            mock.patch("deployer.journal.recover_incomplete", side_effect=[True, False]),
        ):
            result = self.deploy_fails("--all", pattern="Immediate recovery failed", changes_home=FAILS_PARTWAY)
        self.assert_refusal(
            result.output,
            "ERROR: Immediate recovery failed; deployment evidence and the lock's record were retained.",
            "The next run removes the record and retries recovery. If that fails too, reconcile the run by hand. "
            f"{SEE_RECOVERY_FAILED}",
        )


class BackupRemedyTests(RemedyTestCase):
    def test_each_refusal_of_a_backup_destination_ends_with_its_step(self) -> None:
        # Pinned against literals: the steps a rollback prints below each refusal.
        reconcile = (
            "Reconcile the run by hand, then rerun with --dry-run.",
            'See "When recovery fails" in docs/recovery.md.',
        )
        with self.assertRaises(DeployError) as raised:
            journal.prepare_backup_destination(DISK, self.paths, "run-1", "alpha", "claude")
        self.assertEqual(
            (
                f"ERROR: Deployment destination is missing: {forward(self.skills_dir)}",
                "Put the folder back, or reconcile the run by hand, then rerun with --dry-run.",
                'See "When recovery fails" in docs/recovery.md.',
            ),
            raised.exception.lines,
        )
        self.skills_dir.parent.mkdir(parents=True, exist_ok=True)
        self.skills_dir.write_text("", encoding="utf-8")
        with self.assertRaises(DeployError) as raised:
            journal.prepare_backup_destination(DISK, self.paths, "run-1", "alpha", "claude")
        self.assertEqual(
            f"ERROR: Deployment destination is not a directory: {forward(self.skills_dir)}", raised.exception.lines[0]
        )
        self.skills_dir.unlink()
        self.skills_dir.mkdir(parents=True)
        for run_id, item, problem in (
            ("..", "alpha", "ERROR: journal run ID '..' is a dot segment"),
            ("run-1", "a/b", "ERROR: backup item 'a/b' contains path separator"),
        ):
            with self.subTest(run_id=run_id, item=item), self.assertRaises(DeployError) as raised:
                journal.prepare_backup_destination(DISK, self.paths, run_id, item, "claude")
            self.assertEqual((problem, *reconcile), raised.exception.lines)
        outside = forward(self.root / "outside")
        real = platform_support.canonical_directory

        def escaping(path: Path) -> str:
            # The run's backup folder, and only it, resolves outside the root.
            return outside if Path(path).name == "run-1" else real(path)

        with (
            mock.patch("deployer.platform_support.canonical_directory", side_effect=escaping),
            self.assertRaises(DeployError) as raised,
        ):
            journal.prepare_backup_destination(DISK, self.paths, "run-1", "alpha", "claude")
        self.assertEqual(
            (
                f"ERROR: Backup path resolves outside deployment root: {outside}",
                "Replace it with a real directory after verifying its contents, then retry.",
                SEE_BACKUPS,
            ),
            raised.exception.lines,
        )

    def test_leftover_transient_backup_points_at_backups(self) -> None:
        self.fixture()
        self.deploy_ok("--all")
        self.write(self.skills_dir / "alpha.deploying-bak" / "stale.txt", "stale\n")
        result = self.deploy_fails("--all", pattern="transient backup already exists")
        self.assert_refusal(
            result.output,
            "ERROR: Refusing to deploy 'alpha': transient backup already exists at "
            f"{forward(self.skills_dir / 'alpha.deploying-bak')}",
            "Resolve or remove the stale backup after verifying its contents, then retry.",
            SEE_BACKUPS,
        )

    def test_an_existing_permanent_backup_keeps_the_copy_beside_its_item_and_says_to_move_it(self) -> None:
        self.fixture()
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "local change\n")
        existing = self.root / "existing-backup"
        # Something stands there; an empty folder there is the step's own reservation, which it reclaims (below).
        self.write(existing / "SKILL.md", "an earlier copy\n")
        with mock.patch("deployer.journal.prepare_backup_destination", return_value=existing):
            result = self.deploy_ok("--all", "--force-item", "alpha")
        transient = self.skills_dir / "alpha.deploying-bak"
        self.assertIn(
            f"  WARNING: alpha's previous copy is kept at {forward(transient)}, since it could not be moved to "
            f".backups/{self.manifest()['last_run_id']}/alpha: Something is already at {forward(existing)}. Move it "
            f"out of the root after checking it. {SEE_BACKUPS}",
            result.output.splitlines(),
        )
        self.assertIn("local change", (transient / "SKILL.md").read_text(encoding="utf-8"))

    def test_an_empty_folder_at_this_run_s_place_is_reclaimed_and_the_copy_kept_there(self) -> None:
        """An empty folder at this run's place under .backups is the reservation fsops.move's fallback made there: the
        place is .backups/<run-id> under this run's own ID, which journal.new_run_id never draws while a folder there
        names it, so in a real run nothing else puts a folder there but this run, and a kill between the reservation
        and the rename leaves it empty. The step reclaims it and keeps the copy there, with no warning."""
        self.fixture()
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "local change\n")
        reserved = self.root / "reserved-backup"
        reserved.mkdir()
        with mock.patch("deployer.journal.prepare_backup_destination", return_value=reserved):
            result = self.deploy_ok("--all", "--force-item", "alpha")
        self.assertNotIn("WARNING", result.output)
        self.assertFalse((self.skills_dir / "alpha.deploying-bak").exists())
        self.assertIn("local change", (reserved / "SKILL.md").read_text(encoding="utf-8"))

    def test_an_earlier_run_s_empty_permanent_backup_is_never_this_run_s_place_and_is_kept_as_it_is(self) -> None:
        # A backup of an item the user emptied is an empty folder, kept under its own run's ID. A run keeps its copy
        # under its own ID, which journal.new_run_id never draws while a .backups/<run-id> folder names it, so the
        # empty folder a run reclaims as fsops.move's reservation is never an earlier run's backup.
        self.fixture()
        self.deploy_ok("--all")
        earlier = self.skills_dir / ".backups" / "20250101-000000-0000" / "alpha"
        earlier.mkdir(parents=True)
        self.append(self.skills_dir / "alpha" / "SKILL.md", "local change\n")
        result = self.deploy_ok("--all", "--force-item", "alpha")
        run = self.manifest()["last_run_id"]
        self.assertNotIn("WARNING", result.output)
        self.assertTrue(earlier.is_dir())
        self.assertEqual([], list(earlier.iterdir()))
        self.assertIn("local change", (self.skills_dir / ".backups" / run / "alpha" / "SKILL.md").read_text("utf-8"))

    def test_a_backups_folder_that_is_a_link_is_refused_as_an_unsafe_destination(self) -> None:
        self.fixture()
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "local change\n")
        outside = self.root / "outside-backups"
        outside.mkdir()
        make_directory_link(self.skills_dir / ".backups", outside)
        reason = f"ERROR: Backup path contains a symlink or junction: {forward(self.skills_dir / '.backups')}"
        remedy = "Replace it with a real directory after verifying its contents, then retry."
        # Refused before the first change, so the home is unchanged and nothing reaches the link's target.
        result = self.deploy_fails("--all", "--force-item", "alpha", pattern="Backup path contains a symlink")
        self.assert_refusal(result.output, reason, remedy)
        self.assertNotIn("unsafe permanent backup destination", result.output)
        self.assertEqual([], list(outside.iterdir()))

    def test_a_backups_folder_that_becomes_a_link_during_the_run_keeps_the_copy_beside_its_item(self) -> None:
        self.fixture()
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "local change\n")
        outside = self.root / "outside-backups"
        outside.mkdir()
        make_directory_link(self.skills_dir / ".backups", outside)
        # The check before the first change passed, as it does when the link appears while the run is under way.
        with mock.patch("deployer.journal.check_backup_root"):
            result = self.deploy_ok("--all", "--force-item", "alpha")
        self.assertIn(
            "since it could not be moved to .backups/"
            f"{self.manifest()['last_run_id']}/alpha: Backup path contains a symlink or junction: "
            f"{forward(self.skills_dir / '.backups')}",
            result.output,
        )
        self.assertTrue((self.skills_dir / "alpha.deploying-bak" / "SKILL.md").is_file())
        self.assertEqual([], list(outside.iterdir()))


class LockRemedyTests(RemedyTestCase):
    def write_lock(self, info: dict[str, Any] | None) -> None:
        self.lock_dir.mkdir(parents=True)
        if info is not None:
            self.write(self.lock_dir / "token", "old-token")
            self.write(self.lock_dir / "info.json", json.dumps(info))

    def test_running_deployment_says_to_wait(self) -> None:
        self.fixture()
        self.write_lock({"pid": 4242, "token": "old-token", "start_time": 7})
        result = self.deploy_fails("--all", pattern="Another deployment is running", probe=probe_returning(True, 7))
        self.assert_refusal(
            result.output, "ERROR: Another deployment is running (PID 4242).", "Wait for it to finish, then retry."
        )

    def test_unprovable_lock_says_when_to_remove_it(self) -> None:
        stale = (
            f"If no deployment is running, the lock is stale: remove {forward(self.lock_dir)}, then retry.",
            SEE_LOCK,
        )
        self.fixture()
        self.write_lock(None)
        self.assert_refusal(
            self.deploy_fails("--all", pattern="no metadata").output,
            "ERROR: Lock exists but has no metadata (may be initializing).",
            *stale,
        )
        self.write(self.lock_dir / "info.json", json.dumps({"token": "x"}))
        self.assert_refusal(
            self.deploy_fails("--all", pattern="no valid PID").output,
            "ERROR: Lock metadata is malformed (no valid PID): pid must be an integer from 1 to "
            f"{process_identity.PID_MAXIMUM}, found null.",
            *stale,
        )
        info = self.lock_dir / "info.json"
        info.unlink()
        info.mkdir()
        self.assert_refusal(
            self.deploy_fails("--all", pattern="is not a file").output,
            f"ERROR: The lock's metadata at {forward(info)} is not a file.",
            *stale,
        )
        info.rmdir()
        info.write_bytes(b'{"pid": 4242, "token": "\xff"}')
        self.assert_refusal(
            self.deploy_fails("--all", pattern="not UTF-8").output,
            f"ERROR: Lock metadata is malformed: {forward(info)} is not UTF-8 text.",
            *stale,
        )
        self.write(info, json.dumps({"pid": 4242}))
        real_read = Path.read_text

        def read_text(path: Path, *arguments: Any, **options: Any) -> str:
            if path == info:
                raise PermissionError(13, "Access is denied", str(path))
            return real_read(path, *arguments, **options)

        with mock.patch.object(Path, "read_text", read_text):
            self.assert_refusal(
                self.deploy_fails("--all", pattern="Could not read the lock's metadata").output,
                f"ERROR: Could not read the lock's metadata at {forward(info)}: Access is denied.",
                *stale,
            )
        self.write(self.lock_dir / "info.json", json.dumps({"pid": 4242, "start_time": None}))
        self.assert_refusal(
            self.deploy_fails("--all", pattern="cannot be verified", probe=probe_returning(True, 7)).output,
            "ERROR: Lock PID 4242 is alive but its process identity cannot be verified.",
            *stale,
        )
        self.write(self.lock_dir / "info.json", json.dumps({"pid": 4242, "start_time": 7}))
        self.assert_refusal(
            self.deploy_fails("--all", pattern="start time cannot be read", probe=probe_returning(True, None)).output,
            "ERROR: Lock PID 4242 is alive but its start time cannot be read.",
            *stale,
        )

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_lock_metadata_that_is_a_link_to_nothing_is_no_metadata_and_its_target_is_never_made(self) -> None:
        # Nothing can be read through the link, so the record reads as one with no metadata yet, never as metadata
        # that is not a file, and judging it writes nothing through the link.
        self.fixture()
        self.write_lock(None)
        target = self.root / "gone.json"
        (self.lock_dir / "info.json").symlink_to(target)
        self.assert_refusal(
            self.deploy_fails("--all", pattern="no metadata").output,
            "ERROR: Lock exists but has no metadata (may be initializing).",
            f"If no deployment is running, the lock is stale: remove {forward(self.lock_dir)}, then retry.",
            SEE_LOCK,
        )
        self.assertFalse(target.exists())

    def test_failed_lock_initialization_says_to_retry_or_remove_the_lock(self) -> None:
        self.fixture()
        real_remove = fsops.remove

        with failing_lock_metadata_write():
            result = self.deploy_fails("--all", pattern="Failed to initialize deployment lock")
        failed = "ERROR: Failed to initialize deployment lock: synthetic metadata write failure"
        self.assert_refusal(result.output, failed, "Retry the deployment.")

        def failing_remove(path: Path) -> None:
            if path == self.lock_dir:
                raise OSError("synthetic remove failure")
            real_remove(path)

        with failing_lock_metadata_write(), mock.patch("deployer.fsops.remove", side_effect=failing_remove):
            result = self.deploy_fails(
                "--all", pattern="Failed to initialize deployment lock", changes_home=TAKES_THE_LOCK
            )
        self.assert_refusal(
            result.output,
            f"{failed}; its record could not be removed either: synthetic remove failure",
            f"Remove {forward(self.lock_dir)} after confirming no deployment is running.",
            SEE_LOCK,
        )

    def test_a_stale_lock_that_cannot_be_removed_says_to_delete_it(self) -> None:
        self.fixture()
        self.write_lock({"pid": 99998, "token": "stale-token", "start_time": 1})
        real_move = fsops.move

        def failing_move(source: Path, destination: Path) -> None:
            if source == self.lock_dir:
                raise OSError(13, "synthetic move failure")
            real_move(source, destination)

        with mock.patch("deployer.fsops.move", side_effect=failing_move):
            result = self.deploy_fails(
                "--all", pattern="Could not remove the stale lock", probe=probe_returning(False, None)
            )
        self.assert_refusal(
            result.output,
            f"ERROR: Could not remove the stale lock {forward(self.lock_dir)}: synthetic move failure.",
            "Delete it once no deployment is running, then retry.",
            SEE_LOCK,
        )

    def test_a_record_that_cannot_be_made_names_the_reason(self) -> None:
        self.fixture()
        real_make_directory = fsops.make_directory

        def denied(path: Path) -> None:
            if path == self.lock_dir:
                raise PermissionError(13, "Access is denied", str(path))
            real_make_directory(path)

        with mock.patch("deployer.fsops.make_directory", side_effect=denied):
            result = self.deploy_fails("--all", pattern="make the deployment lock's record")
        self.assertIn(
            f"ERROR: Could not make the deployment lock's record: {forward(self.lock_dir)}: Access is denied\n",
            result.output,
        )
        self.assertFalse(self.paths.lock_file.exists())

    def test_a_record_an_older_deployer_makes_meanwhile_says_to_wait(self) -> None:
        self.fixture()
        with contended_lock(self.lock_dir, {"pid": 5151, "token": "older-token", "start_time": 9}):
            result = self.deploy_fails(
                "--all", pattern="Another deployment is running", changes_home="an older deployer makes its record"
            )
        self.assert_refusal(
            result.output, "ERROR: Another deployment is running (PID 5151).", "Wait for it to finish, then retry."
        )


class RecoveryGuideTests(unittest.TestCase):
    def test_the_stopped_recovery_line_is_the_one_interrupted_deployments_quotes(self) -> None:
        # The guide owns the wording a user reads, so the constant the deployer prints is held to it.
        guide = (REPOSITORY_ROOT / "docs" / "recovery.md").read_text(encoding="utf-8")
        section = guide.split("\n## Interrupted deployments\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn(f"followed by `{errors.RECOVERY_STOPPED}`, and exits 1", section)

    def test_every_section_a_refusal_names_is_a_heading_of_the_guide(self) -> None:
        self.assertEqual("docs/recovery.md", errors.RECOVERY_GUIDE)
        self.assertEqual(
            (
                "Interrupted deployments",
                "When recovery fails",
                "Backups",
                "The deployment lock",
                "Ownership held by another source",
                "Deploying from another checkout",
                "Deploying an earlier commit",
                "A tool that does not finish",
                "A state file that does not read",
            ),
            errors.RECOVERY_SECTIONS,
        )
        headings = re.findall(
            r"^## (.+)$", (REPOSITORY_ROOT / "docs" / "recovery.md").read_text(encoding="utf-8"), re.MULTILINE
        )
        for section in errors.RECOVERY_SECTIONS:
            self.assertIn(section, headings)

    def test_a_section_the_guide_lacks_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            errors.see_recovery("Recovering")

    def test_readme_links_the_guide(self) -> None:
        self.assertIn("[Recovery](docs/recovery.md)", (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8"))


def test_a_backup_goes_below_a_deployment_root_whose_path_holds_an_uppercase_letter(tmp_path: Path) -> None:
    # The root's key and its backups' key are made alike, so a case-sensitive root with uppercase in its path is not
    # read as one its backups leave. Both answers of the volume are asked on every platform, whichever this one gives.
    for folds in (True, False):
        paths = Paths(tmp_path / "source", tmp_path / f"Home-{folds}")
        paths.dest_dir.mkdir(parents=True)
        with mock.patch("path_keys.folds_case", return_value=folds):
            destination = journal.prepare_backup_destination(DISK, paths, "run-1", "demo", "claude")
        assert destination == paths.dest_dir / ".backups" / "run-1" / "demo"
        assert destination.parent.is_dir()
