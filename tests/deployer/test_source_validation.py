from __future__ import annotations

import contextlib
import json
import re
import shutil
import sys
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from harness import (
    DEPLOY_COMMAND,
    REPOSITORY_ROOT,
    DeployerTestCase,
    Deployment,
    Result,
    deployer,
    forward,
    git,
    make_directory_link,
    remove_directory_link,
    tree_state,
)
from test_permission_denial import makes_file_links

from deployer import config, journal, manifest, names, paths, platform_support, report, source
from deployer.errors import DeployError

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

# The step a source.json the deployer cannot read names, written out here rather than read from the deployer.
SOURCE_JSON_REMEDY = (
    "Put back the checkout's source.json as its last commit holds it, which 'git show HEAD:source.json' prints, "
    "then retry."
)


class ConfigValidationTests(DeployerTestCase):
    def test_spaces_in_configured_path_expand(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", 'for d in "{{REPOS_ROOT}}"/*/; do echo "$d"; done', ["REPOS_ROOT"])
        self.make_config(repos_root=self.root / "My Projects")
        self.deploy_ok("--all")
        self.assertIn(forward(self.root / "My Projects"), self.skill_text("alpha"))
        self.assertNotIn("{{REPOS_ROOT}}", self.skill_text("alpha"))

    def test_disallowed_character_in_path_is_rejected(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Path {{REPOS_ROOT}}", ["REPOS_ROOT"])
        self.write(self.config_file(), f"_source_id=test/skills\nREPOS_ROOT={forward(self.root)}/A&B\n")
        self.deploy_fails("--all", pattern="contains disallowed character '&' at position")

    def other_home(self, name: str) -> Path:
        home = self.root / name
        for directory in (".claude/skills", ".claude/deployer/config", ".claude/deployer/staging"):
            (home / directory).mkdir(parents=True)
        self.make_config()
        shutil.copy2(self.config_file(), home / self.config_file().relative_to(self.home))
        return home

    def test_a_home_path_outside_the_derived_allowlist_is_refused_before_any_change(self) -> None:
        # Rendering escapes only the contexts it knows, so the allowlist guards derived values as it guards
        # configured ones.
        self.make_source_json()
        self.make_skill("alpha", "Home {{HOME}}", ["HOME"])
        for name, character in (("O'Neil", "'"), ("Tom & Jerry", "&")):
            with self.subTest(home=name):
                home = self.other_home(name)
                result = self.deploy_fails("--all", home=home, pattern="contains disallowed character")
                self.assertEqual(1, result.code, result.output)
                position = forward(home).index(character)
                self.assertIn(
                    f"ERROR: HOME (the home folder) contains disallowed character '{character}' at position "
                    f"{position}\n"
                    "Derived paths may contain only letters, digits, spaces, and / : . @ _ ( ) -.\n"
                    "Skills cannot be deployed into a home folder whose path has other characters.\n",
                    result.output,
                )
                self.assertNotIn("configure", result.output)
                self.assertEqual([], sorted(path.name for path in (home / ".claude" / "skills").iterdir()))

    def test_a_source_checkout_path_outside_the_derived_allowlist_is_refused(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Source {{SOURCE_ROOT}}", ["SOURCE_ROOT"])
        self.make_config()
        checkout = self.snapshot_source("checkout #2")
        result = self.deploy_fails("--all", source=checkout, pattern="contains disallowed character")
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            "ERROR: SOURCE_ROOT (the source checkout) contains disallowed character '#' at position "
            f"{forward(checkout).index('#')}\n"
            "Derived paths may contain only letters, digits, spaces, and / : . @ _ ( ) -.\n"
            "Move the checkout to a path without other characters, then deploy from there.\n",
            result.output,
        )
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_a_home_path_with_letters_of_any_script_and_spaces_deploys(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Home {{HOME}}", ["HOME"])
        home = self.other_home("José Łukasz (home)")
        result = self.deploy("--all", home=home)
        self.assertEqual(0, result.code, result.output)
        self.assertIn(
            f"Home {forward(home)}", (home / ".claude" / "skills" / "alpha" / "SKILL.md").read_text(encoding="utf-8")
        )

    def test_missing_config_is_reported_and_nothing_is_touched(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.deploy_fails("--all", pattern="No config found")
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_unknown_token_fails_staging(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Path is {{UNKNOWN_VAR}}")
        self.make_config()
        result = self.deploy_fails("--all", pattern="Unexpanded tokens found in staged output")
        self.assertIn("alpha/SKILL.md:", result.output)
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_crlf_config_is_rejected(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.repos.mkdir()
        self.write(self.config_file(), f"_source_id=test/skills\r\nREPOS_ROOT={forward(self.repos)}\r\n")
        self.deploy_fails("--all", pattern="Config line 1 contains a carriage return")

    def test_duplicate_config_key_is_rejected(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test", ["REPOS_ROOT"])
        self.make_config(extra=f"REPOS_ROOT={forward(self.root)}/repos2\n")
        self.deploy_fails("--all", pattern="Duplicate config key: REPOS_ROOT")

    def test_shell_active_characters_are_rejected(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test", ["REPOS_ROOT"])
        self.write(self.config_file(), "_source_id=test/skills\nREPOS_ROOT=$(whoami)\n")
        self.deploy_fails("--all", pattern="shell-active")

    def test_unrecognized_config_key_is_rejected(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.make_config(extra="GH_ORG=someone\n")
        self.deploy_fails("--all", pattern="Config key GH_ORG is not a recognized variable")

    def test_config_source_id_mismatch_is_rejected(self) -> None:
        self.make_source_json("real/source")
        self.make_skill("alpha", "Test")
        self.repos.mkdir()
        self.write(self.config_file("real/source"), f"_source_id=wrong/source\nREPOS_ROOT={forward(self.repos)}\n")
        self.deploy_fails("--all", pattern="does not match source.json")

    def test_repos_root_filesystem_root_is_rejected(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test {{REPOS_ROOT}}", ["REPOS_ROOT"])
        root = "C:/" if platform_support.WINDOWS else "/"
        self.write(self.config_file(), f"_source_id=test/skills\nREPOS_ROOT={root}\n")
        self.deploy_fails("--all", pattern=re.escape(f"must not be a filesystem root (got: {root})"))

    def test_a_configured_path_of_the_other_platforms_form_is_rejected(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test {{REPOS_ROOT}}", ["REPOS_ROOT"])
        value, kind = (
            ("/srv/repos", "an absolute Windows path") if platform_support.WINDOWS else ("C:/repos", "an absolute path")
        )
        self.write(self.config_file(), f"_source_id=test/skills\nREPOS_ROOT={value}\n")
        self.deploy_fails("--all", pattern=re.escape(f"ERROR: REPOS_ROOT must be {kind} (got: {value})"))

    def test_unsupported_platform_is_rejected_before_any_work(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.make_config()
        with mock.patch("deployer.platform_support.sys.platform", "freebsd14"):
            self.deploy_fails("--all", pattern="runs on Windows, Linux, and macOS only")
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_missing_required_variable_names_the_skill(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Root {{REPOS_ROOT}}", ["REPOS_ROOT"])
        self.write(self.config_file(), "_source_id=test/skills\n")
        result = self.deploy_fails("--all", pattern="require variables not set in config: REPOS_ROOT")
        self.assertIn("  alpha -> REPOS_ROOT", result.output)


class MetadataValidationTests(DeployerTestCase):
    def test_invalid_skill_name_is_rejected(self) -> None:
        self.make_source_json()
        self.make_skill("INVALID_NAME", "Test")
        self.make_config()
        self.deploy_fails("--all", pattern="does not match naming grammar")

    def test_skill_name_of_64_characters_is_accepted(self) -> None:
        name = "a" * 64
        self.make_source_json()
        self.make_skill(name, "Test")
        self.make_config()
        self.deploy_ok("--all")
        self.assertTrue((self.skills_dir / name / "SKILL.md").is_file())

    def test_skill_name_of_65_characters_is_rejected(self) -> None:
        name = "a" * 65
        self.make_source_json()
        self.make_skill(name, "Test")
        self.make_config()
        self.deploy_fails("--all", pattern=f"Skill name '{name}' exceeds 64 characters")
        self.assertFalse((self.skills_dir / name).exists())

    def test_bundle_name_length_is_limited_to_64_characters(self) -> None:
        self.make_skill("alpha", "Test")
        self.make_config()
        self.make_source_json(bundles={"b" * 64: {"members": ["alpha"]}})
        self.deploy_ok("--all")
        self.make_source_json(bundles={"b" * 65: {"members": ["alpha"]}})
        self.deploy_fails("--all", pattern=f"Bundle name '{'b' * 65}' is invalid")

    def test_windows_reserved_skill_name_is_rejected(self) -> None:
        self.make_source_json()
        self.make_skill("con", "Test")
        self.make_config()
        self.deploy_fails("--all", pattern=r"ERROR: Skill name 'con' is a Windows reserved name\r?\n")

    def test_frontmatter_name_must_match_directory(self) -> None:
        self.make_source_json()
        directory = self.make_skill("alpha", "Test")
        skill_md = directory / "SKILL.md"
        self.write(skill_md, skill_md.read_text(encoding="utf-8").replace("name: alpha", "name: wrong"))
        self.make_config()
        result = self.deploy_fails("--all", pattern="frontmatter name 'wrong' does not match directory")
        self.assert_refusal(
            result.output,
            "ERROR: Skill 'alpha' frontmatter name 'wrong' does not match directory",
            "Set name to 'alpha' in skills/alpha/SKILL.md's frontmatter; see \"Files\" in docs/adding-a-skill.md.",
        )

    def test_frontmatter_name_may_be_quoted(self) -> None:
        self.make_source_json()
        skill_md = self.make_skill("alpha", "Test") / "SKILL.md"
        self.make_config()
        for declared in ('"alpha"', "'alpha'", '"al\\u0070ha"', "alpha  # comment"):
            with self.subTest(declared=declared):
                self.write(skill_md, f"---\nname: {declared}\ndescription: Test\n---\n\nBody.\n")
                result = self.deploy("--all", "--dry-run")
                self.assertEqual(0, result.code, result.output)

    def test_keys_the_deployer_does_not_read_may_be_structured(self) -> None:
        self.make_source_json()
        skill_md = self.make_skill("alpha", "Test") / "SKILL.md"
        self.write(
            skill_md,
            "---\nname: alpha\ndescription: >-\n  Folded across\n  two lines.\n"
            'hooks:\n  PreToolUse:\n    - matcher: "Bash"\n---\n\nBody.\n',
        )
        self.make_config()
        result = self.deploy("--all", "--dry-run")
        self.assertEqual(0, result.code, result.output)

    def test_unreadable_frontmatter_is_rejected_with_its_reason(self) -> None:
        self.make_source_json()
        skill_md = self.make_skill("alpha", "Test") / "SKILL.md"
        self.make_config()
        cases = {
            "---\nname: alpha\n": "frontmatter is not closed",
            "# No frontmatter\n": "no frontmatter",
            "---\nname: alpha\nname: alpha\n---\n": "name appears more than once",
            "---\nname:\n  nested: alpha\n---\n": "name: a nested mapping is not supported",
            "---\nname: [alpha]\n---\n": "name must be a single value, not a list",
        }
        for text, reason in cases.items():
            with self.subTest(reason=reason):
                self.write(skill_md, text)
                result = self.deploy_fails(
                    "--all", pattern=re.escape(f"Skill 'alpha' frontmatter cannot be read: {reason}")
                )
                self.assert_refusal(
                    result.output,
                    f"ERROR: Skill 'alpha' frontmatter cannot be read: {reason}",
                    f'Correct the frontmatter of {forward(skill_md)}; see "Files" in docs/adding-a-skill.md.',
                )

    def test_skill_without_metadata_is_rejected(self) -> None:
        self.make_source_json()
        (self.source / "skills" / "orphan").mkdir()
        self.write(
            self.source / "skills" / "orphan" / "SKILL.md", '---\nname: orphan\ndescription: "Orphan skill"\n---\n'
        )
        self.make_config()
        self.deploy_fails("--all", pattern="has no matching deploy-meta/orphan.json")

    def test_a_skill_under_a_directory_that_is_not_a_skill_is_refused(self) -> None:
        # The skills directory is flat: a skill nested under a category folder is refused by its path, never skipped,
        # though its metadata is in place.
        self.make_source_json()
        self.make_skill("alpha", "Alpha content")
        directory = self.make_skill("beta", "Beta content")
        shutil.move(directory, self.source / "skills" / "a category" / "beta")
        self.make_config()
        self.deploy_fails(
            "--all", pattern=r"SKILL\.md must be directly under skills/<name>: .*/skills/a category/beta/SKILL\.md"
        )

    def test_skill_directory_containing_nested_skill_md_is_rejected(self) -> None:
        self.make_source_json()
        directory = self.make_skill("alpha", "Alpha content")
        (directory / "nested").mkdir()
        self.write(directory / "nested" / "SKILL.md", "---\nname: nested\n---\n")
        self.make_config()
        self.deploy_fails("--all", pattern=r"SKILL\.md must be directly under skills/<name>: .*/alpha/nested/SKILL\.md")

    def test_a_name_the_deployer_reads_spelled_in_another_case_is_refused_by_name_on_every_platform(self) -> None:
        # Windows opens another case's spelling as the name and Linux passes it over, so each is refused on both, before
        # rendering, where the staged files are keyed by their own spelling.
        def entry_file(spelling: str) -> tuple[Path, Path, str]:
            skill = self.source / "skills" / "alpha"
            return (
                skill / "SKILL.md",
                skill / spelling,
                f"ERROR: Skill 'alpha' entry file {forward(skill / spelling)} is ",
            )

        def metadata(spelling: str) -> tuple[Path, Path, str]:
            meta = self.source / "deploy-meta"
            return meta / "alpha.json", meta / spelling, f"ERROR: Metadata file {forward(meta / spelling)} is "

        def top_level(name: str, spelling: str, what: str) -> Callable[[], tuple[Path, Path, str]]:
            return lambda: (
                self.source / name,
                self.source / spelling,
                f"ERROR: {what} {forward(self.source / spelling)} is ",
            )

        rows: dict[str, tuple[Callable[[], tuple[Path, Path, str]], str]] = {
            "skill.md": (lambda: entry_file("skill.md"), "SKILL.md"),
            "Skill.MD": (lambda: entry_file("Skill.MD"), "SKILL.md"),
            "alpha.JSON": (lambda: metadata("alpha.JSON"), "alpha.json"),
            "Source.json": (top_level("source.json", "Source.json", "The source file"), "source.json"),
            "Skills": (top_level("skills", "Skills", "The source folder"), "skills"),
            "Deploy-Meta": (top_level("deploy-meta", "Deploy-Meta", "The source folder"), "deploy-meta"),
            "Agents": (top_level("agents", "Agents", "The source folder"), "agents"),
            "Guide.md": (
                lambda: (
                    self.source / "skills" / "guide.md",
                    self.source / "skills" / "Guide.md",
                    f"ERROR: Shared asset 'guide.md' file {forward(self.source / 'skills' / 'Guide.md')} is ",
                ),
                "guide.md",
            ),
        }
        self.make_source_json(shared_assets={"guide.md": "owner"})
        self.make_skill("alpha", "Alpha content", shared_deps=["guide.md"])
        self.make_shared_asset("guide.md", "Guide")
        (self.source / "agents").mkdir()
        self.make_config()
        for case, (where, name) in rows.items():
            with self.subTest(case=case):
                spelled, other, refusal = where()
                # A rename through a third name, which a file system that folds case needs to change only the case.
                interim = spelled.with_name(spelled.name + ".renaming")
                spelled.rename(interim)
                interim.rename(other)
                try:
                    for arguments in (("--all", "--dry-run"), ("--all",)):
                        result = self.deploy_fails(*arguments, pattern=re.escape(refusal))
                        self.assert_refusal(
                            result.output,
                            f"{refusal}spelled in another case than {name}.",
                            f"Rename it {name}, then retry.",
                        )
                        self.assertNotIn("Traceback", result.output)
                finally:
                    # The next row starts from the source as spelled, whatever this one found.
                    other.rename(interim)
                    interim.rename(spelled)

    def test_a_flat_skills_directory_deploys_each_skill_beside_a_shared_asset(self) -> None:
        self.make_source_json(shared_assets={"guide.md": "owner"})
        self.make_skill("alpha", "Alpha content")
        self.make_skill("beta", "Beta content", shared_deps=["guide.md"])
        self.make_shared_asset("guide.md", "Guide")
        self.make_config()
        self.deploy_ok("--all")
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertIn("Beta content", self.skill_text("beta"))

    def test_invalid_metadata_shape_is_rejected(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"required_vars": "HOME"}))
        self.make_config()
        self.deploy_fails("--all", pattern="deploy-meta/alpha.json has an invalid metadata shape")

    def test_metadata_or_a_source_json_past_the_json_limits_is_refused_by_its_named_line(self) -> None:
        # An integer past Python's digit limit raises ValueError, nesting past the recursion limit RecursionError, and
        # a repeated key or NaN is JSON another reader would read differently; each is refused, never unclassified.
        unreadable = {
            "digits": '{"required_vars": [], "batch": ' + "1" * 5000 + "}",
            "nesting": '{"required_vars": ' + "[" * 100000 + "]" * 100000 + "}",
            "repeated key": '{"required_vars": [], "required_vars": ["HOME"]}',
            "nan": '{"required_vars": [], "batch": NaN}',
        }
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.make_config()
        for case, text in unreadable.items():
            with self.subTest(case=case):
                self.write(self.source / "deploy-meta" / "alpha.json", text)
                result = self.deploy_fails("--dry-run", pattern="deploy-meta/alpha.json has an invalid metadata shape")
                self.assertNotIn("FAILED", result.stdout + result.stderr)
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({}))
        source_json = self.source / "source.json"
        malformed = (
            f"ERROR: source.json is malformed: {forward(source_json)} is not a JSON object the deployer reads.",
            SOURCE_JSON_REMEDY,
        )
        for case, text in {**unreadable, "an array": "[]"}.items():
            with self.subTest(case=f"source.json {case}"):
                self.write(source_json, text.replace('"required_vars"', '"id"'))
                result = self.deploy_fails("--dry-run", pattern="ERROR: source.json is malformed")
                self.assert_refusal(result.output, *malformed)
                self.assertNotIn("FAILED", result.stdout + result.stderr)
        source_json.write_bytes(b'{"id": "test/skills", "name": "\xff"}')
        result = self.deploy_fails("--dry-run", pattern="ERROR: source.json is malformed")
        self.assert_refusal(
            result.output,
            f"ERROR: source.json is malformed: {forward(source_json)} is not UTF-8 text.",
            SOURCE_JSON_REMEDY,
        )
        self.assertNotIn("FAILED", result.stdout + result.stderr)

    def test_declared_tools_must_be_a_list_of_known_tools(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.make_config()
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"tools": "gh"}))
        self.deploy_fails("--all", pattern="deploy-meta/alpha.json has an invalid metadata shape")
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"tools": ["gh", "jq"]}))
        self.deploy_fails(
            "--all",
            pattern=r"Skill 'alpha' declares unknown tool 'jq' "
            r"\(known tools: copilot, dotnet, dotnet-format, gh, pdftotext\)",
        )
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"tools": ["gh", "copilot", "gh"]}))
        self.deploy_ok("--all")

    def test_optional_tools_are_known_tools_a_skill_does_not_also_require(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.make_config()
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"optional_tools": "gh"}))
        self.deploy_fails("--all", pattern="deploy-meta/alpha.json has an invalid metadata shape")
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"optional_tools": ["jq"]}))
        self.deploy_fails(
            "--all",
            pattern=r"Skill 'alpha' declares unknown tool 'jq' "
            r"\(known tools: copilot, dotnet, dotnet-format, gh, pdftotext\)",
        )
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"tools": ["gh"], "optional_tools": ["gh"]}))
        self.deploy_fails("--all", pattern="Skill 'alpha' declares tool 'gh' both required and optional")
        self.write(
            self.source / "deploy-meta" / "alpha.json",
            json.dumps({"tools": ["dotnet-format"], "optional_tools": ["gh"]}),
        )
        self.deploy_ok("--all")

    def test_runtime_support_names_every_runtime_with_a_known_level_need_and_reason(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.make_config()
        partial = {"level": "partial", "needs": ["user-only-start"], "reason": "Start it interactively."}
        cases = [
            ("full", "runtime_support must be an object keyed by runtime"),
            ({"claude-code": "full", "codex": "full"}, "runtime_support does not declare copilot-cli"),
            (
                {"claude-code": "full", "codex": "full", "copilot-cli": "full", "gemini": "full"},
                "runtime_support names unknown runtime 'gemini'",
            ),
            ({"claude-code": "full", "codex": "yes", "copilot-cli": "full"}, 'codex must be "full" or an object'),
            (
                {"claude-code": "full", "codex": "full", "copilot-cli": {**partial, "needs": ["telepathy"]}},
                "copilot-cli needs unknown capability 'telepathy'",
            ),
            (
                {"claude-code": "full", "codex": "full", "copilot-cli": {**partial, "needs": []}},
                "copilot-cli is partial but names no need",
            ),
            (
                {"claude-code": "full", "codex": "full", "copilot-cli": {**partial, "reason": " "}},
                "copilot-cli is partial without a one-line reason",
            ),
            (
                {"claude-code": "full", "codex": {"level": "none"}, "copilot-cli": "full"},
                "codex is none without a one-line reason",
            ),
            (
                {"claude-code": "full", "codex": "full", "copilot-cli": {**partial, "level": "most"}},
                "copilot-cli has level 'most'; an object's level is partial or none",
            ),
        ]
        for value, message in cases:
            with self.subTest(message=message):
                self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"runtime_support": value}))
                self.deploy_fails("--all", pattern=re.escape(f"deploy-meta/alpha.json: {message}"))
        declared = {
            "claude-code": "full",
            "codex": {"level": "none", "reason": "Not on Codex."},
            "copilot-cli": partial,
        }
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"runtime_support": declared}))
        self.deploy_ok("--all")
        loaded = source.discover(self.paths, source.load_source_id(self.paths))
        support = loaded.skills["alpha"].runtime_support
        self.assertEqual(
            {runtime: (value.level, value.needs, value.reason) for runtime, value in (support or {}).items()},
            {
                "claude-code": ("full", (), ""),
                "codex": ("none", (), "Not on Codex."),
                "copilot-cli": ("partial", ("user-only-start",), "Start it interactively."),
            },
        )

    def test_opt_in_is_a_flag_on_menu_items_only(self) -> None:
        self.make_config()
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"opt_in": "yes"}))
        self.deploy_fails("--all", pattern="deploy-meta/alpha.json has an invalid metadata shape")
        self.write(self.source / "deploy-meta" / "alpha.json", json.dumps({"opt_in": True, "selectable": False}))
        self.deploy_fails("--all", pattern="Skill 'alpha' is opt-in but not selectable; only menu items can be opt-in")
        self.make_skill("alpha", "Test", opt_in=True)
        self.make_source_json(bundles={"pack": {"members": ["alpha"]}})
        self.deploy_fails("--all", pattern="Skill 'alpha' is opt-in but belongs to bundle 'pack'")
        self.make_skill("alpha", "Test")
        self.make_source_json(bundles={"pack": {"members": ["alpha"], "opt_in": "yes"}})
        self.deploy_fails("--all", pattern="Bundle 'pack' opt_in must be true or false")

    def test_a_source_without_source_json_is_refused_naming_its_tree(self) -> None:
        self.make_skill("alpha", "Test")
        self.make_config()
        result = self.deploy_fails("--all", pattern="source.json not found")
        self.assert_lines(result.output, f"ERROR: source.json not found at {forward(self.source)}")

    def test_a_source_id_outside_the_grammar_or_missing_is_refused(self) -> None:
        self.make_skill("alpha", "Test")
        for source_id, shown in (("Test/Skills", "Test/Skills"), ("no-slash", "no-slash"), (None, "null")):
            with self.subTest(source_id=source_id):
                document = {"name": "Test Skills", "shared_assets": {}, "bundles": {}}
                if source_id is not None:
                    document["id"] = source_id
                self.write(self.source / "source.json", json.dumps(document))
                result = self.deploy_fails("--all", pattern="Invalid source ID format")
                self.assert_lines(result.output, f"ERROR: Invalid source ID format: {shown}")

    def test_a_source_id_over_128_characters_is_refused(self) -> None:
        self.make_skill("alpha", "Test")
        self.make_source_json(f"{'a' * 64}/{'b' * 64}")
        result = self.deploy_fails("--all", pattern="exceeds 128 characters")
        self.assert_lines(result.output, "ERROR: Source ID exceeds 128 characters")

    def test_metadata_without_a_skill_directory_is_refused(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.write(self.source / "deploy-meta" / "ghost.json", json.dumps({"required_vars": []}))
        self.make_config()
        result = self.deploy_fails("--all", pattern="has no matching skill directory")
        self.assert_refusal(
            result.output,
            "ERROR: deploy-meta/ghost.json has no matching skill directory",
            'Add skills/ghost/SKILL.md, or remove deploy-meta/ghost.json; see "Files" in docs/adding-a-skill.md.',
        )

    def test_metadata_whose_skill_folder_is_a_file_is_refused_as_no_directory_never_as_none(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.write(self.source / "deploy-meta" / "ghost.json", json.dumps({"required_vars": []}))
        self.write(self.source / "skills" / "ghost", "not a folder\n")
        self.make_config()
        result = self.deploy_fails("--all", pattern="is not a directory")
        self.assert_refusal(
            result.output,
            "ERROR: skills/ghost is not a directory",
            'Make skills/ghost the skill\'s folder, or remove deploy-meta/ghost.json; see "Files" in '
            "docs/adding-a-skill.md.",
        )

    def test_a_skill_folder_whose_skill_md_is_gone_or_a_folder_is_named_as_that_never_as_no_folder(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test")
        self.make_config()
        skill_md = self.source / "skills" / "alpha" / "SKILL.md"
        skill_md.unlink()
        for state in ("missing", "a folder"):
            if state == "a folder":
                skill_md.mkdir()
            with self.subTest(state=state):
                result = self.deploy_fails("--all", pattern="has no SKILL.md file")
                self.assert_refusal(
                    result.output,
                    "ERROR: Skill 'alpha' has no SKILL.md file in skills/alpha",
                    'Add skills/alpha/SKILL.md, or remove deploy-meta/alpha.json; see "Files" in '
                    "docs/adding-a-skill.md.",
                )

    def test_a_required_variable_the_deployer_does_not_declare_is_refused(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test", ["GH_ORG"])
        self.make_config()
        result = self.deploy_fails("--all", pattern="requires unknown variable")
        self.assert_lines(result.output, "ERROR: Skill 'alpha' requires unknown variable 'GH_ORG'")

    def test_an_unknown_or_repeated_skill_dependency_is_refused(self) -> None:
        self.make_source_json()
        self.make_skill("beta", "Beta")
        self.make_config()
        for dependencies, line, step in (
            (
                ["gamma"],
                "ERROR: Skill 'alpha' depends on unknown skill 'gamma'",
                "Remove 'gamma' from skill_deps in deploy-meta/alpha.json, or add the skill; see \"Metadata\" in "
                "docs/adding-a-skill.md.",
            ),
            (
                ["beta", "beta"],
                "ERROR: Skill 'alpha' contains duplicate skill dependency 'beta'",
                "List 'beta' once in skill_deps in deploy-meta/alpha.json.",
            ),
        ):
            with self.subTest(dependencies=dependencies):
                self.make_skill("alpha", "Alpha", skill_deps=dependencies)
                self.assert_refusal(self.deploy_fails("--all", pattern="skill").output, line, step)

    def test_a_directory_link_in_source_is_rejected(self) -> None:
        self.make_source_json()
        directory = self.make_skill("alpha", "Alpha content")
        outside = self.root / "outside-source"
        outside.mkdir()
        self.write(outside / "data.txt", "outside\n")
        make_directory_link(directory / "external", outside)
        self.make_config()
        # Windows makes the link a junction, a reparse point that is no symlink; elsewhere it is a symlink.
        self.deploy_fails("--all", pattern="(?i)Reparse point found" if platform_support.WINDOWS else "Symlink found")
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_a_link_in_source_is_refused_by_its_kind_and_path(self) -> None:
        tree = self.root / "tree"
        outside = self.root / "outside"
        outside.mkdir()
        (tree / "skill").mkdir(parents=True)
        link = tree / "skill" / "external"
        make_directory_link(link, outside)
        # Windows makes the link a junction and elsewhere a symbolic link; each is named by its own kind.
        kind = "Reparse point" if platform_support.WINDOWS else "Symlink"
        real = platform_support.is_junction

        def judging(told: bool) -> Callable[[Path], bool]:
            """is_junction answering `told` for the link and judging every other path itself."""
            return lambda path: told if Path(path) == link else real(path)

        for told, expected in ((None, kind), (True, "Reparse point"), (False, "Symlink")):
            with self.subTest(junction=told):
                judged = (
                    contextlib.nullcontext()
                    if told is None
                    else mock.patch.object(platform_support, "is_junction", side_effect=judging(told))
                )
                with judged, self.assertRaises(DeployError) as raised:
                    source._reject_links(tree)
                self.assertEqual(
                    (
                        f"ERROR: {expected} found in deployable source tree: {platform_support.normalize(link)}",
                        "Replace it with the file or folder it points at, or remove it, then retry.",
                    ),
                    raised.exception.lines,
                )


# The kind a link make_directory_link makes is named by: Windows makes a junction, a reparse point that is no symbolic
# link, and every other platform a symbolic link.
DIRECTORY_LINK_KIND = "Reparse point" if platform_support.WINDOWS else "Symlink"
# The step every refusal of a link in the source names, written out here rather than read from the deployer.
REAL_FOLDER_STEP = "Replace it with the file or folder it points at, or remove it, then retry."


class SourceRootLinkTests(DeployerTestCase):
    """A link at a root the deployer reads, skills/, agents/, deploy-meta/, or source.json, is refused naming it
    before anything renders, as a link below a real root is, so a checkout's content stays inside the checkout."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.make_skill("alpha", "Alpha content")
        self.make_agent("helper", "Inside the checkout.")
        self.make_config()
        self.outside = self.root / "outside"
        self.outside.mkdir()

    def link_root_outside(self, root: str) -> Path:
        """Move the source's `root` folder out of the checkout and put a link to it in its place."""
        link = self.source / root
        moved = self.outside / root
        shutil.move(link, moved)
        if root == "agents":
            (moved / "helper.md").write_bytes((moved / "helper.md").read_bytes() + b"OUTSIDE MARKER\n")
        make_directory_link(link, moved)
        return link

    def assert_link_refused(self, link: Path, kind: str, *arguments: str) -> None:
        result = self.deploy_fails(*arguments, pattern=f"{kind} found in deployable source tree")
        self.assert_refusal(
            result.output,
            f"ERROR: {kind} found in deployable source tree: {platform_support.normalize(link)}",
            REAL_FOLDER_STEP,
        )

    def test_a_link_at_each_source_root_is_refused_by_the_preview_and_the_run(self) -> None:
        for root in ("skills", "agents", "deploy-meta"):
            with self.subTest(root=root):
                link = self.link_root_outside(root)
                for arguments in (("--all", "--dry-run"), ("--all",)):
                    self.assert_link_refused(link, DIRECTORY_LINK_KIND, *arguments)
                self.assertFalse((self.skills_dir / "alpha").exists())
                self.assertFalse((self.claude_agents_dir / "helper.md").exists())
                remove_directory_link(link)
                shutil.move(self.outside / root, link)

    def test_a_link_named_like_metadata_in_deploy_meta_is_refused(self) -> None:
        # A folder named like metadata is passed over, but a link is refused whatever it leads to, as below skills/.
        link = self.source / "deploy-meta" / "gamma.json"
        make_directory_link(link, self.outside)
        self.assert_link_refused(link, DIRECTORY_LINK_KIND, "--all")

    @LINKABLE
    def test_a_symbolic_link_to_a_metadata_file_is_refused_not_followed(self) -> None:
        metadata = self.source / "deploy-meta" / "alpha.json"
        shutil.move(metadata, self.outside / "alpha.json")
        metadata.symlink_to(self.outside / "alpha.json")
        self.assert_link_refused(metadata, "Symlink", "--all")

    @LINKABLE
    def test_a_symbolic_link_for_source_json_is_refused_not_followed(self) -> None:
        document = self.source / "source.json"
        shutil.move(document, self.outside / "source.json")
        document.symlink_to(self.outside / "source.json")
        for arguments in (("--all", "--dry-run"), ("--all",)):
            self.assert_link_refused(document, "Symlink", *arguments)

    @LINKABLE
    def test_a_symbolic_link_to_nothing_for_source_json_is_refused_not_read_as_missing(self) -> None:
        # A presence check follows a link and reads one to nothing as no source.json, so the link is judged first.
        document = self.source / "source.json"
        document.unlink()
        document.symlink_to(self.root / "nowhere.json")
        self.assert_link_refused(document, "Symlink", "--all")

    @LINKABLE
    def test_a_symbolic_link_to_nothing_at_a_root_is_refused_not_read_as_absent(self) -> None:
        # agents/ and deploy-meta/ may be absent, and a link to nothing reads as missing, so the link is judged first.
        for root in ("agents", "deploy-meta"):
            with self.subTest(root=root):
                link = self.source / root
                shutil.move(link, self.outside / root)
                link.symlink_to(self.root / "nowhere", target_is_directory=True)
                self.assert_link_refused(link, "Symlink", "--all")
                link.unlink()
                shutil.move(self.outside / root, link)

    def test_source_json_judged_a_link_is_refused_on_every_platform(self) -> None:
        # Windows makes a link to a file only with a privilege, so the probe is told source.json is one there too.
        document = self.source / "source.json"
        real = platform_support.is_link_or_junction

        def judging(path: Path) -> bool:
            return Path(path) == document or real(path)

        reads: dict[str, Callable[[], object]] = {
            "load_source_id": lambda: source.load_source_id(self.paths),
            "discover": lambda: source.discover(self.paths, "test/skills"),
        }
        with mock.patch.object(platform_support, "is_link_or_junction", side_effect=judging):
            for name, read in reads.items():
                with self.subTest(read=name):
                    with self.assertRaises(DeployError) as raised:
                        read()
                    self.assertEqual(
                        (
                            f"ERROR: Symlink found in deployable source tree: {platform_support.normalize(document)}",
                            REAL_FOLDER_STEP,
                        ),
                        raised.exception.lines,
                    )


class RenamedValidationTests(DeployerTestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_skill("alpha", "Alpha")
        self.make_config()

    def test_a_rename_record_maps_old_names_to_skills_of_the_source(self) -> None:
        self.make_source_json(renamed={"beta": "alpha"})
        self.deploy_ok("--all")

    def test_a_malformed_rename_record_is_refused_before_anything_changes(self) -> None:
        self.make_source_json(bundles={"suite": {"members": ["alpha"]}})
        cases = {
            "an object": ["beta"],
            "an invalid old name": {"Beta": "alpha"},
            "still a skill": {"alpha": "alpha"},
            "still a skill or bundle": {"suite": "alpha"},
            "no skill of this source": {"beta": "gamma"},
            "to 7, which is no skill": {"beta": 7},
        }
        for message, renamed in cases.items():
            with self.subTest(message=message):
                document = json.loads((self.source / "source.json").read_text(encoding="utf-8"))
                document["renamed"] = renamed
                (self.source / "source.json").write_text(json.dumps(document), encoding="utf-8")
                self.deploy_fails("--all", pattern=re.escape(message))
        shape = (
            "Make renamed in source.json map each old name to the name of one of the source's skills; see \"Renaming "
            'a skill" in docs/adding-a-skill.md.'
        )
        for renamed, error in (
            (["beta"], "ERROR: source.json renamed must be an object mapping each old skill name to its new name"),
            ({"beta": "gamma"}, "ERROR: source.json renames 'beta' to \"gamma\", which is no skill of this source"),
            ({"beta": 7}, "ERROR: source.json renames 'beta' to 7, which is no skill of this source"),
        ):
            with self.subTest(step_after=error):
                document = json.loads((self.source / "source.json").read_text(encoding="utf-8"))
                document["renamed"] = renamed
                (self.source / "source.json").write_text(json.dumps(document), encoding="utf-8")
                self.assert_refusal(self.deploy_fails("--all", pattern="renamed|renames").output, error, shape)


class SharedAssetValidationTests(DeployerTestCase):
    def test_missing_owned_shared_asset_is_rejected(self) -> None:
        self.make_source_json(shared_assets={"nonexistent.md": "owner"})
        self.make_skill("alpha", "Test")
        self.make_config()
        self.deploy_fails("--all", pattern="declares 'nonexistent.md' as owned but file not found")

    def test_undeclared_shared_dependency_is_rejected(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test", shared_deps=["nonexistent-dep.md"])
        self.make_config()
        self.deploy_fails("--all", pattern="declares shared_dep 'nonexistent-dep.md' but it is not in source.json")

    def test_skill_and_shared_asset_names_cannot_collide(self) -> None:
        self.make_source_json(shared_assets={"alpha": "owner"})
        # The asset's path is the skill's own directory, so declaring it is the collision.
        self.make_skill("alpha", "Skill alpha")
        self.make_config()
        self.deploy_fails("--all", pattern="collides with a skill of the same name")

    def test_unsafe_shared_asset_name_is_rejected(self) -> None:
        self.make_source_json(shared_assets={"../escape.md": "owner"})
        self.make_skill("alpha", "Test")
        self.make_config()
        self.deploy_fails("--all", pattern="shared asset name '../escape.md' contains path separator")

    def write_shared_assets(self, value: object) -> None:
        self.make_source_json()
        document = json.loads((self.source / "source.json").read_text(encoding="utf-8"))
        document["shared_assets"] = value
        (self.source / "source.json").write_text(json.dumps(document), encoding="utf-8")

    def test_shared_assets_that_is_not_an_object_fails_discovery(self) -> None:
        self.make_skill("alpha", "Test")
        self.make_config()
        for value in (["shared.md"], "shared.md", None):
            for arguments in (("--all", "--dry-run"), ("check",)):
                with self.subTest(value=value, arguments=arguments):
                    self.write_shared_assets(value)
                    result = self.run_cli(*arguments)
                    self.assertEqual(1, result.code, result.output)
                    self.assert_refusal(
                        result.output,
                        "ERROR: source.json shared_assets must be an object mapping each asset to its role",
                        SHARED_SHAPE,
                    )

    def test_a_role_that_is_not_a_string_fails_discovery_naming_the_asset(self) -> None:
        self.make_skill("alpha", "Test")
        self.make_config()
        for role in (1, None, ["owner"]):
            with self.subTest(role=role):
                self.write_shared_assets({"shared.md": role})
                result = self.deploy_fails(
                    "--all",
                    "--dry-run",
                    pattern="ERROR: source.json shared_assets 'shared.md' has a role that is not a string",
                )
                self.assertEqual(1, result.code)
                self.assert_refusal(
                    result.output,
                    "ERROR: source.json shared_assets 'shared.md' has a role that is not a string",
                    SHARED_SHAPE,
                )


# What a malformed shared_assets in source.json asks of its author, written out rather than read from the
# deployer.
SHARED_SHAPE = (
    "Make shared_assets in source.json map each asset's file name to its role, owner or dependency; see "
    '"Shared assets" in docs/adding-a-skill.md.'
)


class LinkedWorktreeTestCase(DeployerTestCase):
    """A source checkout made a git repository with a linked worktree, for the classes below."""

    def make_linked_worktree(self) -> Path:
        self.make_source_json()
        self.make_skill("alpha", "Worktree fixture")
        self.make_config()
        git(self.source, "init", "-q", "-b", "main")
        git(self.source, "add", ".")
        git(self.source, "commit", "-q", "-m", "fixture")
        linked = self.root / "Linked Tree (task)"
        git(self.source, "worktree", "add", "-q", "-b", "task", str(linked))
        return linked

    def deploy_fails_from(self, directory: Path, *arguments: str) -> Result:
        return self.deploy_fails(*arguments, source=directory, pattern="ERROR: ")


class SourceCheckoutTests(LinkedWorktreeTestCase):
    def test_deploying_from_a_linked_worktree_is_refused_before_any_change(self) -> None:
        linked = self.make_linked_worktree()
        result = self.deploy_fails_from(linked, "--all")
        self.assert_refusal(
            result.output,
            f"ERROR: {forward(linked)} is a linked git worktree.",
            "Deploy from the main checkout on main instead. See docs/parallel-sessions.md.",
        )
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assertFalse(self.manifest_file.exists())
        self.assertFalse((self.home / ".claude" / "deployer" / ".deploy.lock.d").exists())

    def test_a_dry_run_from_a_linked_worktree_and_a_deploy_from_the_main_checkout_are_allowed(self) -> None:
        linked = self.make_linked_worktree()
        self.deploy_from(linked, "--all", "--dry-run")
        self.deploy_from(self.source, "--all")
        manifest = json.loads(self.manifest_file.read_text(encoding="utf-8"))
        self.assertEqual(forward(self.source), forward(manifest["sources"]["test/skills"]["source_dir"]))

    def test_a_dry_run_is_exempt_from_the_linked_worktree_refusal_alone_and_refuses_another_checkout(self) -> None:
        # The deployment refuses a linked worktree before it takes the lock, since a deployment records the path a
        # worktree loses when its task ends; a dry run records nothing, so it runs there while nothing else refuses it.
        linked = self.make_linked_worktree()
        refused = self.deploy_fails_from(linked, "--all")
        self.assertIn(f"ERROR: {forward(linked)} is a linked git worktree.", refused.output)
        self.deploy_from(linked, "--all", "--dry-run")
        # Once the main checkout is the recorded source, the worktree is another checkout, which a dry run refuses as
        # the deployment does.
        self.deploy_from(self.source, "--all")
        dry = self.deploy_fails_from(linked, "--all", "--dry-run")
        self.assertIn(f"ERROR: Source 'test/skills' is deployed from {forward(self.source)}", dry.output)
        self.assertIn(f"not from this checkout, {forward(linked)}.", dry.output)

    def test_a_git_file_without_a_common_directory_is_not_a_linked_worktree(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Submodule-style fixture")
        self.make_config()
        module = self.root / "modules" / "source"
        module.parent.mkdir(parents=True)
        # A repository whose .git file names its git directory, as a submodule's does: one with no commondir. It holds
        # a commit, since a deployment from a checkout whose commit git cannot name is refused.
        git(self.source, "init", "-q", "-b", "main", "--separate-git-dir", forward(module))
        git(self.source, "add", "-A")
        git(self.source, "commit", "-q", "-m", "Fixture source")
        self.assertTrue((self.source / ".git").is_file())
        self.assertFalse((module / "commondir").exists())
        self.assertFalse(source.is_linked_worktree(self.source))
        self.deploy_ok("--all")


class OtherCheckoutTests(LinkedWorktreeTestCase):
    """The manifest records the checkout each source deploys from; another checkout must take the source over."""

    def deployed_clone(self) -> Path:
        self.make_source_json()
        self.make_skill("alpha", "Alpha from the first clone")
        self.make_config()
        self.deploy_ok("--all")
        clone = self.snapshot_source("Second Clone (2)")
        skill = clone / "skills" / "alpha" / "SKILL.md"
        skill.write_bytes(skill.read_bytes().replace(b"first", b"second"))
        return clone

    def recorded_source_dir(self) -> str:
        return forward(Path(self.manifest()["sources"]["test/skills"]["source_dir"]))

    def refusal(self, clone: Path, gone: str = "") -> str:
        return (
            f"ERROR: Source 'test/skills' is deployed from {forward(self.source)}{gone}, not from this checkout, "
            f"{forward(clone)}.\n"
            f"Deploy from {forward(self.source)}; or, if this checkout replaces it, rerun with --take-over-source to "
            "record this checkout as its source.\n"
            'See "Deploying from another checkout" in docs/recovery.md.\n'
        )

    def assert_refused_unchanged(self, clone: Path, *arguments: str, gone: str = "") -> None:
        manifest = self.manifest_file.read_bytes()
        result = self.deploy_fails_from(clone, *arguments)
        self.assertIn(self.refusal(clone, gone), result.output)
        self.assertEqual(manifest, self.manifest_file.read_bytes())
        self.assertIn("Alpha from the first clone", self.skill_text("alpha"))
        self.assertFalse((self.home / ".claude" / "deployer" / ".deploy.lock.d").exists())

    def test_a_second_clone_of_the_same_source_is_refused_before_any_change(self) -> None:
        clone = self.deployed_clone()
        self.assert_refused_unchanged(clone, "--all")
        self.deploy_ok("--all")

    def test_a_recorded_checkout_that_no_longer_exists_is_named_as_gone(self) -> None:
        clone = self.deployed_clone()
        shutil.rmtree(self.source)
        self.assert_refused_unchanged(clone, "--all", gone=", which no longer exists")

    def test_take_over_source_records_the_new_checkout_and_deploys_from_it(self) -> None:
        clone = self.deployed_clone()
        result = self.deploy_from(clone, "--all", "--take-over-source")
        self.assertIn(
            f"Taking over source 'test/skills' from {forward(self.source)}: 1 skill, 0 shared assets, "
            "1 runtime adapter, 0 agents.\n"
            f"This checkout, {forward(clone)}, is recorded as their source when this deployment commits.\n",
            result.output,
        )
        self.assertEqual(forward(clone), self.recorded_source_dir())
        self.assertIn("Alpha from the second clone", self.skill_text("alpha"))
        self.assertNotIn("Taking over", self.deploy_from(clone, "--all").output)
        result = self.deploy_fails_from(self.source, "--all")
        self.assertIn(f"ERROR: Source 'test/skills' is deployed from {forward(clone)}, not from this", result.output)

    def test_an_uninstall_removes_every_kind_and_keeps_the_source_entry_and_its_checkout(self) -> None:
        """As docs/installation.md's "Uninstalling" says: a later clone must still take the source over."""
        self.make_source_json(shared_assets={"shared.md": "owner"})
        self.make_shared_asset("shared.md")
        self.make_agent("reviewer")
        self.make_skill("alpha", "Alpha from the first clone", shared_deps=["shared.md"], agent_deps=["reviewer"])
        self.make_config()
        self.deploy_ok("--all")
        installed = [
            self.skills_dir / "alpha",
            self.skills_dir / "shared.md",
            self.agents_dir / "alpha",
            self.claude_agents_dir / "reviewer.md",
        ]
        self.assertTrue(all(path.exists() for path in installed))
        self.deploy_ok(stdin="none\n")
        self.assertEqual([], [path for path in installed if path.exists()])
        entry = self.manifest()["sources"]["test/skills"]
        self.assertEqual(forward(self.source), self.recorded_source_dir())
        self.assertEqual(
            {"skills": {}, "shared": {}, "wrappers": {}, "agents": {}},
            {key: entry[key] for key in ("skills", "shared", "wrappers", "agents")},
        )
        clone = self.snapshot_source("Second Clone (2)")
        self.assert_refused_unchanged_after_uninstall(clone)
        self.deploy_from(clone, "--all", "--take-over-source")
        self.assertEqual(forward(clone), self.recorded_source_dir())

    def assert_refused_unchanged_after_uninstall(self, clone: Path) -> None:
        manifest = self.manifest_file.read_bytes()
        result = self.deploy_fails_from(clone, "--all")
        self.assertIn(self.refusal(clone), result.output)
        self.assertEqual(manifest, self.manifest_file.read_bytes())
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_take_over_source_from_the_recorded_checkout_changes_nothing_about_it(self) -> None:
        self.deployed_clone()
        result = self.deploy_ok("--all", "--take-over-source")
        self.assertNotIn("Taking over", result.output)
        self.assertEqual(forward(self.source), self.recorded_source_dir())

    def test_migration_from_a_second_clone_needs_take_over_source(self) -> None:
        self.make_source_json("test/old")
        self.make_skill("beta", "Beta")
        self.make_config("test/old")
        self.deploy_from(self.snapshot_source("old"), "--all")
        self.remove_skill("beta")
        clone = self.deployed_clone()
        self.make_skill("beta", "Beta")
        shutil.copytree(self.source / "skills" / "beta", clone / "skills" / "beta")
        shutil.copy2(self.source / "deploy-meta" / "beta.json", clone / "deploy-meta" / "beta.json")
        self.assert_refused_unchanged(clone, "--migrate-from", "test/old")
        self.assertIn("beta", self.owned("skills", "test/old"))
        result = self.deploy_from(clone, "--migrate-from", "test/old", "--take-over-source")
        self.assertIn("Moved ownership from 'test/old' to 'test/skills'.", result.output)
        self.assertIn("beta", self.owned("skills"))
        self.assertEqual(forward(clone), self.recorded_source_dir())

    def test_take_over_source_with_nothing_to_migrate_still_records_the_checkout(self) -> None:
        self.make_source_json("test/old")
        self.make_skill("beta", "Beta")
        self.make_config("test/old")
        self.deploy_from(self.snapshot_source("old"), "--all")
        self.remove_skill("beta")
        clone = self.deployed_clone()
        manifest = self.manifest_file.read_bytes()
        self.assert_refused_unchanged(clone, "--migrate-from", "test/old")
        self.assertEqual(manifest, self.manifest_file.read_bytes())
        result = self.deploy_from(clone, "--migrate-from", "test/old", "--take-over-source")
        self.assertIn("No intersecting ownership entries to migrate from 'test/old'.", result.output)
        self.assertIn(f"Recorded this checkout, {forward(clone)}, as the source of 'test/skills'.", result.output)
        self.assertEqual(forward(clone), self.recorded_source_dir())
        self.assertIn("beta", self.owned("skills", "test/old"))
        self.assertEqual(["alpha"], list(self.owned("skills")))
        self.assertNotIn("Taking over", self.deploy_from(clone, "--all").output)
        self.assertIn("Alpha from the second clone", self.skill_text("alpha"))

    def test_nothing_to_migrate_from_the_recorded_checkout_changes_nothing(self) -> None:
        self.make_source_json("test/old")
        self.make_skill("beta", "Beta")
        self.make_config("test/old")
        self.deploy_from(self.snapshot_source("old"), "--all")
        self.remove_skill("beta")
        self.deployed_clone()
        manifest = self.manifest_file.read_bytes()
        result = self.deploy_ok("--migrate-from", "test/old", "--take-over-source")
        self.assertIn("No intersecting ownership entries to migrate from 'test/old'.", result.output)
        self.assertNotIn("Recorded this checkout", result.output)
        self.assertEqual(manifest, self.manifest_file.read_bytes())

    def test_a_linked_worktree_is_refused_even_with_take_over_source(self) -> None:
        linked = self.make_linked_worktree()
        self.deploy_ok("--all")
        result = self.deploy_fails_from(linked, "--all", "--take-over-source")
        self.assertIn(f"ERROR: {forward(linked)} is a linked git worktree.", result.output)
        self.assertEqual(forward(self.source), self.recorded_source_dir())

    def test_a_dry_run_from_a_second_clone_is_refused_as_the_deployment_refuses_it(self) -> None:
        clone = self.deployed_clone()
        answers = []
        for arguments in (("--all",), ("--all", "--dry-run")):
            result = self.deploy_fails(*arguments, pattern="not from this checkout", source=clone)
            self.assertNotIn("UNCHANGED", result.output)
            answers.append([line for line in result.output.splitlines() if line.startswith("ERROR: ")])
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(forward(self.source), self.recorded_source_dir())

    def test_a_dry_run_with_take_over_source_previews_the_takeover_and_changes_nothing(self) -> None:
        clone = self.deployed_clone()
        # The new checkout holds a skill the recorded one never deployed.
        self.make_skill("beta", "Beta, only in the new checkout")
        shutil.copytree(self.source / "skills" / "beta", clone / "skills" / "beta")
        shutil.copy2(self.source / "deploy-meta" / "beta.json", clone / "deploy-meta" / "beta.json")
        home = tree_state(self.home)
        dry = self.deploy_from(clone, "--all", "--take-over-source", "--dry-run")
        self.assertIn(
            f"Would take over source 'test/skills' from {forward(self.source)}: 1 skill, 0 shared assets, "
            "1 runtime adapter, 0 agents.\n"
            f"This checkout, {forward(clone)}, would be recorded as their source if a deployment committed.\n",
            dry.output,
        )
        self.assertNotIn("Taking over", dry.output)
        self.assertEqual(home, tree_state(self.home))
        self.assertEqual(forward(self.source), self.recorded_source_dir())
        # It plans as the deployment with the flag does: each item under the label of the action the deployment takes.
        deployed = self.deploy_from(clone, "--all", "--take-over-source")
        as_planned = {applied: planned for planned, applied in report.ACTION_LABELS.values()}
        self.assertEqual(
            self.listed(dry.output), [(as_planned[label], item) for label, item in self.listed(deployed.output)]
        )
        # A label of more than one word is compared too: the new checkout's beta is a fresh install.
        self.assertIn(("UPDATE", "alpha"), self.listed(dry.output))
        self.assertIn(("FRESH INSTALL", "beta"), self.listed(dry.output))
        self.assertIn(("INSTALLED", "beta"), self.listed(deployed.output))
        self.assertEqual(forward(clone), self.recorded_source_dir())

    @staticmethod
    def listed(output: str) -> list[tuple[str, str]]:
        """Each item a report lists, with the label it is listed under, as `UPDATE (1):` or `FRESH INSTALL (1):`
        heads its items."""
        rows: list[tuple[str, str]] = []
        label = ""
        for line in output.splitlines():
            heading = re.fullmatch(r"([A-Z]+(?: [A-Z]+)*) \(\d+\):", line)
            if heading is not None:
                label = heading.group(1)
            elif label and line.startswith("  ") and line.strip():
                rows.append((label, line.split()[0]))
            else:
                label = ""
        return rows

    def test_a_dry_run_with_take_over_source_from_a_linked_worktree_is_refused_as_the_deployment_refuses_it(
        self,
    ) -> None:
        linked = self.make_linked_worktree()
        self.deploy_ok("--all")
        recorded = self.manifest_file.read_bytes()
        answers = []
        for arguments in (("--all", "--take-over-source"), ("--all", "--take-over-source", "--dry-run")):
            result = self.deploy_fails_from(linked, *arguments)
            self.assertIn(f"ERROR: {forward(linked)} is a linked git worktree.", result.output)
            self.assertNotIn("take over", result.output)
            answers.append([line for line in result.output.splitlines() if line.startswith("ERROR: ")])
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(recorded, self.manifest_file.read_bytes())


class CanaryHomeTests(LinkedWorktreeTestCase):
    """--canary-home deploys into a throwaway home, which is allowed from a linked worktree."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.canary = self.root / "Canary Home (1)"
        self.canary.mkdir()

    def run_from(self, directory: Path, *arguments: str) -> Result:
        return self.deploy(
            *arguments, source=directory, refusal_home=self.canary if "--canary-home" in arguments else self.home
        )

    def test_a_canary_refusal_that_changes_its_home_fails_the_test(self) -> None:
        linked = self.make_linked_worktree()

        def refuse(*_arguments: object) -> None:
            self.write(self.canary / "unexpected.txt", "mutation\n")
            raise DeployError("ERROR: synthetic canary refusal")

        with (
            mock.patch("deployer.source._discover", side_effect=refuse),
            self.assertRaisesRegex(AssertionError, "the refusal changed the home"),
        ):
            self.run_from(linked, "--canary-home", str(self.canary), "--all")

    def assert_untouched(self, result: Result, pattern: str, code: int) -> None:
        self.assertEqual(code, result.code, result.output)
        self.assertRegex(result.output, pattern)
        self.assertEqual([], list(self.canary.iterdir()))
        self.assertFalse(self.manifest_file.exists())

    def assert_canary_usage_error(self, directory: Path, value: str, message: str) -> None:
        before = tree_state(self.root)
        result = self.run_from(directory, "--canary-home", value, "--all")
        self.assertEqual(2, result.code, result.output)
        self.assertEqual(
            f"\nERROR: {message}\nRun '{DEPLOY_COMMAND} --help' for usage.\n\n",
            result.output,
        )
        self.assertEqual(before, tree_state(self.root), result.output)

    def test_a_linked_worktree_deploys_into_an_empty_temporary_home(self) -> None:
        linked = self.make_linked_worktree()
        self.make_skill("beta", "Repositories under {{REPOS_ROOT}}", ["REPOS_ROOT"])
        shutil.copytree(self.source / "skills" / "beta", linked / "skills" / "beta")
        shutil.copy2(self.source / "deploy-meta" / "beta.json", linked / "deploy-meta" / "beta.json")
        # The real home's configuration is never read: this one would fail to parse.
        self.write(self.config_file(), "not a configuration\n")
        result = self.run_from(linked, "--canary-home", str(self.canary), "--all")
        self.assertEqual(0, result.code, result.output)
        manifest = json.loads(
            (self.canary / ".claude" / "skills" / ".deploy-manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(forward(linked), forward(manifest["sources"]["test/skills"]["source_dir"]))
        self.assertTrue((self.canary / ".agents" / "skills" / "alpha" / "SKILL.md").is_file())
        rendered = (self.canary / ".claude" / "skills" / "beta" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn(f"Repositories under {forward(self.canary)}/repos", rendered)
        self.assertTrue((self.canary / "repos").is_dir())
        self.assertTrue((self.canary / ".deploy-canary-home").is_file())
        self.assertEqual([], list(self.canary.rglob("*.config")))
        self.assertEqual(b"not a configuration\n", self.config_file().read_bytes())
        self.assertFalse(self.manifest_file.exists())
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_a_marked_canary_home_takes_a_second_source(self) -> None:
        linked = self.make_linked_worktree()
        self.assertEqual(0, self.run_from(linked, "--canary-home", str(self.canary), "--all").code)
        other = self.root / "other"
        (other / "skills" / "gamma").mkdir(parents=True)
        (other / "deploy-meta").mkdir()
        (other / "source.json").write_text(json.dumps({"id": "test/other"}), encoding="utf-8")
        self.write(other / "skills" / "gamma" / "SKILL.md", '---\nname: gamma\ndescription: "Gamma"\n---\n\nGamma\n')
        (other / "deploy-meta" / "gamma.json").write_text("{}", encoding="utf-8")
        result = self.run_from(other, "--canary-home", str(self.canary), "--all")
        self.assertEqual(0, result.code, result.output)
        manifest = json.loads(
            (self.canary / ".claude" / "skills" / ".deploy-manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual({"test/skills", "test/other"}, set(manifest["sources"]))

    def test_a_directory_outside_the_temporary_directory_is_refused_before_any_change(self) -> None:
        linked = self.make_linked_worktree()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        with mock.patch("tempfile.gettempdir", return_value=str(elsewhere)):
            self.assert_canary_usage_error(
                linked,
                str(self.canary),
                f"--canary-home must be inside the temporary directory {forward(elsewhere)} "
                f"(got: {forward(self.canary)})",
            )

    def test_the_temporary_directory_itself_is_refused(self) -> None:
        linked = self.make_linked_worktree()
        with mock.patch("tempfile.gettempdir", return_value=str(self.canary)):
            self.assert_canary_usage_error(
                linked,
                str(self.canary),
                f"--canary-home must be inside the temporary directory {forward(self.canary)} "
                f"(got: {forward(self.canary)})",
            )

    def test_a_directory_with_unmarked_content_is_refused(self) -> None:
        linked = self.make_linked_worktree()
        (self.canary / ".claude").mkdir()
        self.assert_canary_usage_error(
            linked,
            str(self.canary),
            "--canary-home must be an empty directory or one an earlier --canary-home deployment used: "
            f"{forward(self.canary)}",
        )
        self.assertEqual([".claude"], [entry.name for entry in self.canary.iterdir()])

    def test_a_directory_finder_opened_counts_as_empty_and_one_holding_another_file_of_that_name_does_not(self) -> None:
        store = self.canary / ".DS_Store"
        store.write_bytes(b"\x00\x00\x00\x01Bud1" + b"\x00" * 16)
        self.assertEqual(self.canary.resolve(), paths.canary_home(str(self.canary)).resolve())
        self.assertTrue(store.is_file())
        store.write_bytes(b"notes")
        self.assert_canary_usage_error(
            self.make_linked_worktree(),
            str(self.canary),
            "--canary-home must be an empty directory or one an earlier --canary-home deployment used: "
            f"{forward(self.canary)}",
        )

    def test_a_relative_missing_or_file_path_and_a_junction_are_refused(self) -> None:
        linked = self.make_linked_worktree()
        target = self.root / "target"
        target.mkdir()
        junction = self.root / "junction"
        make_directory_link(junction, target)
        (self.root / "file").write_text("", encoding="utf-8")
        for value, message in (
            ("relative-home", "--canary-home must be an absolute path (got: relative-home)"),
            (
                str(self.root / "missing"),
                f"--canary-home must be an existing directory: {forward(self.root / 'missing')}",
            ),
            (str(self.root / "file"), f"--canary-home must be an existing directory: {forward(self.root / 'file')}"),
            (str(junction), f"--canary-home must not be a symlink or junction: {forward(junction)}"),
        ):
            with self.subTest(value=value):
                self.assert_canary_usage_error(linked, value, message)
        self.assertEqual([], list(target.iterdir()))

    def test_an_empty_or_blank_canary_home_is_refused_as_no_absolute_path(self) -> None:
        # An empty value is the option given, never the option left out, so it is refused as the blank one is rather
        # than read as no canary home, which would refuse the linked worktree or, from a clone, deploy for real.
        linked = self.make_linked_worktree()
        for directory in (linked, self.source):
            for value in ("", " "):
                with self.subTest(directory=directory.name, value=value):
                    self.assert_canary_usage_error(directory, value, "--canary-home must be an absolute path (got: )")
        self.assertFalse(self.manifest_file.exists())

    def test_dry_run_migration_and_take_over_cannot_use_a_canary_home(self) -> None:
        linked = self.make_linked_worktree()
        for extra, pattern in (
            (("--dry-run",), "--canary-home cannot be combined with --dry-run"),
            (("--migrate-from", "test/old"), "--canary-home cannot be combined with --migrate-from"),
            (("--take-over-source",), "--canary-home cannot be combined with --take-over-source"),
        ):
            with self.subTest(extra=extra):
                self.assert_untouched(self.run_from(linked, "--canary-home", str(self.canary), *extra), pattern, 2)

    def test_every_configured_variable_has_a_canary_folder_or_a_default(self) -> None:
        self.assertEqual({"REPOS_ROOT": "repos"}, config.CANARY_DIRECTORIES)
        self.assertEqual(set(config.DIRECTORY_VARIABLES), set(config.CANARY_DIRECTORIES))
        self.assertEqual(set(config.CONFIGURED_VARIABLES), set(config.CANARY_DIRECTORIES) | set(config.DEFAULTS))
        values = config.canary("test/skills", self.canary, self.root)
        self.assertEqual("release", values["UPDATE_CHANNEL"])

    def test_without_the_flag_a_linked_worktree_is_still_refused(self) -> None:
        linked = self.make_linked_worktree()
        result = self.run_from(linked, "--all")
        self.assert_untouched(result, "is a linked git worktree", 1)


class DerivedAllowlistTests(unittest.TestCase):
    def test_derived_paths_admit_letters_of_any_script_and_path_punctuation_only(self) -> None:
        # A home and a checkout as each platform names them absolutely, which abspath leaves as they are.
        profiles, source = ("D:/profiles", Path("C:/src")) if platform_support.WINDOWS else ("/home", Path("/src"))
        for name in ("Jos\u00e9", "\u0141ukasz M\u00fcller", "\u7530\u4e2d", "first.last@corp", "a_b-c (2)"):
            with self.subTest(allowed=name):
                home = f"{profiles}/{name}"
                self.assertEqual(home, config.derived_values(Path(home), source)["HOME"])
        for character in "'\"$`&;#%!^=+,~[]{}":
            with self.subTest(refused=character):
                with self.assertRaisesRegex(DeployError, re.escape(f"disallowed character '{character}'")):
                    config.derived_values(Path(f"{profiles}/a{character}b"), source)
                with self.assertRaisesRegex(DeployError, re.escape(f"disallowed character '{character}'")):
                    config.derived_values(Path(f"{profiles}/a"), source / f"a{character}b")
        derived = config.derived_values(Path(f"{profiles}/a"), source)
        self.assertEqual({"HOME", "SOURCE_ROOT", "PYTHON"}, set(derived))
        # The interpreter is the platform's Python command, never a path, so no allowlist of path characters holds it.
        self.assertEqual(platform_support.PYTHON, derived["PYTHON"])

    if not platform_support.WINDOWS:

        def test_a_backslash_in_a_derived_path_is_a_character_of_the_name_and_refused(self) -> None:
            with self.assertRaisesRegex(DeployError, re.escape("HOME (the home folder) contains disallowed character")):
                config.derived_values(Path("/home/you/a\\b"), Path("/src"))


# The fixture each test below takes by name, which pytest finds where the suite imports it.
__all__ = ["deployer"]


@pytest.mark.parametrize("name", ["a", "alpha-2", "2-alpha"])
def test_a_skill_name_of_lowercase_digits_and_inner_hyphens_deploys_and_is_removed(
    deployer: Deployment, name: str
) -> None:
    deployer.make_source_json()
    deployer.make_skill(name, "Test")
    deployer.make_config()
    deployer.deploy_ok("--all")
    deployer.remove_skill(name)
    deployer.deploy_ok("--all")


@pytest.mark.parametrize(
    "name", ["-alpha", "alpha-", "alpha--beta", "alpha---beta", "alpha_beta", "alpha.beta", "Alpha"]
)
def test_a_skill_name_outside_the_grammar_is_refused(deployer: Deployment, name: str) -> None:
    deployer.make_source_json()
    deployer.make_skill(name, "Test")
    deployer.make_config()
    deployer.deploy_fails("--all", pattern=f"Skill name '{re.escape(name)}' does not match naming grammar")


# The grammar names were held to before the Agent Skills rule against consecutive hyphens, which a home deployed then
# may record: lowercase letters, digits, and hyphens, none first or last.
EARLIER_GRAMMAR = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")


def test_a_bundle_named_with_consecutive_hyphens_is_refused(deployer: Deployment) -> None:
    deployer.make_skill("alpha", "Test")
    deployer.make_config()
    deployer.make_source_json(bundles={"suite--all": {"members": ["alpha"]}})
    deployer.deploy_fails("--all", pattern=re.escape("ERROR: Bundle name 'suite--all' is invalid"))
    deployer.make_source_json(bundles={"suite-all": {"members": ["alpha"]}})
    deployer.deploy_ok("--all")


def test_a_renamed_old_name_with_consecutive_hyphens_is_refused(deployer: Deployment) -> None:
    deployer.make_skill("alpha", "Test")
    deployer.make_config()
    deployer.make_source_json(renamed={"old--alpha": "alpha"})
    deployer.deploy_fails(
        "--all", pattern=re.escape("ERROR: source.json renamed names an invalid old name 'old--alpha'")
    )
    deployer.make_source_json(renamed={"old-alpha": "alpha"})
    deployer.deploy_ok("--all")


def test_an_agent_named_with_consecutive_hyphens_is_refused(deployer: Deployment) -> None:
    deployer.make_source_json()
    deployer.make_skill("alpha", "Test", agent_deps=["code--reviewer"])
    deployer.make_agent("code--reviewer")
    deployer.make_config()
    deployer.deploy_fails(
        "--all", pattern=re.escape("ERROR: Agent name 'code--reviewer' does not match naming grammar")
    )
    assert not (deployer.claude_agents_dir / "code--reviewer.md").exists()


def _deploy_under_the_earlier_grammar(deployer: Deployment) -> None:
    """A home that recorded skill alpha--beta and its agent code--reviewer, deployed before the rule."""
    deployer.make_source_json()
    deployer.make_skill("alpha--beta", "Test", agent_deps=["code--reviewer"])
    deployer.make_agent("code--reviewer")
    deployer.make_config()
    with mock.patch.object(source, "NAME_PATTERN", EARLIER_GRAMMAR):
        deployer.deploy_ok("--all")
    assert (deployer.skills_dir / "alpha--beta" / "SKILL.md").is_file()
    assert (deployer.claude_agents_dir / "code--reviewer.md").is_file()
    assert (deployer.agents_dir / "alpha--beta").is_dir()


def test_a_name_deployed_before_the_rule_is_refused_in_the_source_not_in_the_manifest(deployer: Deployment) -> None:
    _deploy_under_the_earlier_grammar(deployer)
    deployer.deploy_fails("--all", pattern=re.escape("ERROR: Skill name 'alpha--beta' does not match naming grammar"))


def _rename_in_the_source(deployer: Deployment) -> None:
    """The source's names, alpha--beta and code--reviewer, renamed to ones the rule allows."""
    deployer.remove_skill("alpha--beta")
    (deployer.source / "agents" / "code--reviewer.md").unlink()
    deployer.make_skill("alpha-beta", "Test", agent_deps=["code-reviewer"])
    deployer.make_agent("code-reviewer")


def test_a_name_deployed_before_the_rule_is_removed_once_the_source_renames_it(deployer: Deployment) -> None:
    _deploy_under_the_earlier_grammar(deployer)
    _rename_in_the_source(deployer)
    deployer.deploy_ok("--all")
    assert not (deployer.skills_dir / "alpha--beta").exists()
    assert not (deployer.agents_dir / "alpha--beta").exists()
    assert not (deployer.claude_agents_dir / "code--reviewer.md").exists()
    assert (deployer.skills_dir / "alpha-beta" / "SKILL.md").is_file()
    assert (deployer.claude_agents_dir / "code-reviewer.md").is_file()


def test_a_rename_with_no_renamed_entry_drops_an_opt_in_request_and_keeps_a_modified_copy(deployer: Deployment) -> None:
    """What the upgrade note promises a home that deployed a name with consecutive hyphens, renamed in the source with
    no renamed entry, since a renamed old name with -- is refused: every run, an uninstall too, is refused until the
    source renames it; then the opt-in request is not carried to the new name, and a modified copy stays."""
    deployer.make_source_json()
    deployer.make_skill("opt--in", "Test", opt_in=True)
    deployer.make_skill("edited--skill", "Test")
    deployer.make_config()
    with mock.patch.object(source, "NAME_PATTERN", EARLIER_GRAMMAR):
        deployer.deploy_ok("--all", "--include", "opt--in")
    edited = deployer.skills_dir / "edited--skill" / "SKILL.md"
    edited.write_text(edited.read_text(encoding="utf-8") + "\nA local change.\n", encoding="utf-8")
    for arguments in (("--uninstall",), ("--all",)):
        deployer.deploy_fails(*arguments, pattern=re.escape("does not match naming grammar"))
    deployer.remove_skill("opt--in")
    deployer.remove_skill("edited--skill")
    deployer.make_skill("opt-in", "Test", opt_in=True)
    deployer.make_skill("edited-skill", "Test")
    deployer.deploy_ok("--all")
    assert not (deployer.skills_dir / "opt--in").exists()
    assert not (deployer.skills_dir / "opt-in").exists()
    assert "A local change." in edited.read_text(encoding="utf-8")
    assert (deployer.skills_dir / "edited-skill" / "SKILL.md").is_file()
    deployer.deploy_ok("--all", "--include", "opt-in")
    assert (deployer.skills_dir / "opt-in" / "SKILL.md").is_file()


def test_a_name_deployed_before_the_rule_is_removed_by_an_uninstall_once_the_source_renames_it(
    deployer: Deployment,
) -> None:
    _deploy_under_the_earlier_grammar(deployer)
    _rename_in_the_source(deployer)
    deployer.deploy_ok("--uninstall")
    assert not (deployer.skills_dir / "alpha--beta").exists()
    assert not (deployer.agents_dir / "alpha--beta").exists()
    assert not (deployer.claude_agents_dir / "code--reviewer.md").exists()


@pytest.mark.parametrize(
    ("asset", "reason"),
    [
        (".hidden.md", "starts with dot"),
        ("notes.md.", "has a trailing dot or space"),
        ("notes.md ", "has a trailing dot or space"),
        ("..", "is a dot segment"),
        ("docs\\notes.md", "contains path separator"),
    ],
)
def test_an_unsafe_shared_asset_name_is_refused_before_anything_changes(
    deployer: Deployment, asset: str, reason: str
) -> None:
    deployer.make_source_json(shared_assets={asset: "owner"})
    deployer.make_skill("alpha", "Test", shared_deps=[asset])
    deployer.make_config()
    line = f"ERROR: shared asset name '{asset}' {reason}"
    deployer.deploy_fails("--all", pattern=rf"(?m)^{re.escape(line)}\r?$")


@pytest.mark.parametrize(
    ("asset", "reason"),
    [
        ("alpha.deploying-bak", "ends in '.deploying-bak'"),
        ("Alpha.Deploying-Bak", "ends in '.deploying-bak'"),
        ("notes.tmp.md", "contains '.tmp.'"),
        ("Notes.TMP.md", "contains '.tmp.'"),
    ],
)
def test_a_name_the_deployer_reserves_for_its_own_files_is_refused(
    deployer: Deployment, asset: str, reason: str
) -> None:
    deployer.make_source_json(shared_assets={asset: "owner"})
    deployer.make_shared_asset(asset, "Shared")
    deployer.make_skill("alpha", "Test", shared_deps=[asset])
    deployer.make_config()
    deployer.deploy_fails(
        "--all",
        pattern=re.escape(
            f"ERROR: shared asset name '{asset}' {reason}, which the deployer reserves for its own files"
        ),
    )
    assert not deployer.manifest_file.exists()


@pytest.mark.parametrize("asset", ["journal.jsonl", "Journal.JSONL"])
@pytest.mark.parametrize("arguments", [("--all", "--dry-run"), ("--all",)])
def test_a_shared_asset_named_like_the_runs_journal_is_refused_before_any_change(
    deployer: Deployment, asset: str, arguments: tuple[str, ...]
) -> None:
    # A run stages each shared asset in its staging folder beside the run's journal, so an asset of the journal's name,
    # in any case, would be written where the journal is, and the journal over it.
    deployer.make_source_json(shared_assets={asset: "owner"})
    deployer.make_shared_asset(asset, "Shared")
    deployer.make_skill("alpha", "Test", shared_deps=[asset])
    deployer.make_config()
    result = deployer.deploy_fails(*arguments, pattern=re.escape(f"ERROR: Shared asset '{asset}'"))
    deployer.assert_refusal(
        result.output,
        f"ERROR: Shared asset '{asset}' takes the name of a run's journal, 'journal.jsonl', which the deployer "
        "reserves for its own files.",
        'Rename the asset; see "Shared assets" in docs/adding-a-skill.md.',
    )
    assert not deployer.manifest_file.exists()


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("alpha.deploying-bak", "ends in '.deploying-bak'"),
        ("ALPHA.DEPLOYING-BAK", "ends in '.deploying-bak'"),
        ("a.tmp.1", "contains '.tmp.'"),
        ("agent.TMP.md", "contains '.tmp.'"),
    ],
)
def test_every_reader_of_item_names_refuses_a_reserved_name(name: str, reason: str) -> None:
    expected = f"ERROR: item '{name}' {reason}, which the deployer reserves for its own files"
    assert expected == names.safe_name_problem(name, "item")


@pytest.mark.parametrize(
    "name",
    [
        "alpha",
        "notes.md",
        "deploying-bak.md",
        "tmp.md",
        "alpha.deploying-bak.md",
        "my notes.md",
        "a.b.c",
        "notes-1_final.md",
    ],
)
def test_a_safe_item_name_is_accepted(name: str) -> None:
    assert names.safe_name_problem(name, "item") is None


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("docs/notes.md", "contains path separator"),
        ("docs\\notes.md", "contains path separator"),
        (".", "is a dot segment"),
        ("..", "is a dot segment"),
        (".hidden", "starts with dot"),
        ("...", "starts with dot"),
        ("notes&.md", "contains disallowed character"),
        ("notes.md.", "has a trailing dot or space"),
        ("notes.md ", "has a trailing dot or space"),
    ],
)
def test_each_unsafe_item_name_is_refused_with_its_own_line(name: str, reason: str) -> None:
    assert f"ERROR: item '{name}' {reason}" == names.safe_name_problem(name, "item")


def test_an_empty_item_name_is_refused() -> None:
    assert names.safe_name_problem("", "item") == "ERROR: Empty item"


@pytest.mark.parametrize("name", ["con", "PRN", "Aux", "nul", "com1", "COM9", "lpt1", "LPT9"])
def test_item_and_skill_names_refuse_the_same_windows_device_names(name: str) -> None:
    for item in (name, f"{name}.md", f"{name}.tar.gz"):
        assert f"ERROR: item '{item}' is a Windows reserved name" == names.safe_name_problem(item, "item")
    assert not source.is_valid_name(name.lower())


@pytest.mark.parametrize("name", ["console", "con-alpha", "nul-check", "com", "lpt10", "aux2"])
def test_a_name_that_only_starts_like_a_device_is_accepted(name: str) -> None:
    assert names.safe_name_problem(name, "item") is None
    assert names.safe_name_problem(f"{name}.md", "item") is None
    assert source.is_valid_name(name)


class ContractValueTests(unittest.TestCase):
    """Values a user's files or an older deployer read, each held against a literal written here, not the constant."""

    def test_the_transient_backup_suffix_is_the_one_the_name_check_reserves_and_the_journal_records(self) -> None:
        self.assertEqual(".deploying-bak", names.BACKUP_SUFFIX)
        self.assertEqual("alpha.deploying-bak", names.transient_name("alpha"))
        self.assertIn("ends in '.deploying-bak'", names.safe_name_problem("alpha.deploying-bak", "Skill") or "")
        backup = {
            "op": "backup",
            "item": "alpha",
            "from": "skills/alpha",
            "to": "skills/alpha.deploying-bak",
            "retain": False,
            "backup_hash": "sha256:" + "0" * 64,
        }
        self.assertTrue(journal.valid_entry(backup, "run"))
        self.assertFalse(journal.valid_entry({**backup, "to": "skills/alpha.other-bak"}, "run"))
        preserve = {"op": "preserve", "item": "alpha", "from": "skills/alpha.deploying-bak", "to": ".backups/run/alpha"}
        self.assertTrue(journal.valid_entry(preserve, "run"))

    def test_the_deletion_name_is_the_one_docs_recovery_names_and_no_item_can_take(self) -> None:
        # A pinned contract value: "Backups" in docs/recovery.md tells users a copy being deleted is
        # .<name>.deploying-del, and its leading dot keeps it apart from every safe item name.
        self.assertEqual(".alpha.deploying-del", names.deletion_name("alpha"))
        self.assertIn("starts with dot", names.safe_name_problem(names.deletion_name("alpha"), "Skill") or "")
        self.assertIn("`.<name>.deploying-del`", (REPOSITORY_ROOT / "docs" / "recovery.md").read_text(encoding="utf-8"))

    def test_a_spare_deletion_name_is_the_one_docs_recovery_names_and_no_other_items_deletion_name(self) -> None:
        # A pinned contract value: "Backups" in docs/recovery.md tells users a copy deleted while a leftover holds the
        # deletion name is .<name>.deploying-del.<token>, eight lowercase hex digits.
        self.assertEqual(".alpha.deploying-del.0123abcd", names.spare_deletion_name("alpha", "0123abcd"))
        self.assertIn(
            "`.<name>.deploying-del.<token>`", (REPOSITORY_ROOT / "docs" / "recovery.md").read_text(encoding="utf-8")
        )
        for token in ("0123abc", "0123abcde", "0123ABCD", "deploying"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                names.spare_deletion_name("alpha", token)
        self.assertEqual(
            "0123abcd", names.spare_deletion_token(".alpha.deploying-del.0123abcd", ".alpha.deploying-del")
        )
        # No deletion name of another item reads as one of alpha's spare names: every one ends in .deploying-del or in
        # a token of its own item.
        for other in (
            ".alpha.deploying-del",
            ".alpha.deploying-del.deploying-del",
            ".alpha.deploying-del.0123abcd.deploying-del",
            ".alpha.deploying-del.0123abcd.deploying-del.89abcdef",
            ".alphabet.deploying-del.0123abcd",
        ):
            with self.subTest(other=other):
                self.assertIsNone(names.spare_deletion_token(other, ".alpha.deploying-del"))

    def test_this_source_records_each_renamed_skill_under_its_old_name(self) -> None:
        """An installation under an old name moves to the new one only while source.json records the pair."""
        document = json.loads((REPOSITORY_ROOT / "source.json").read_text(encoding="utf-8"))
        self.assertEqual("ejryan89/coding-agent-skills", document["id"])
        self.assertEqual(
            {
                "analyze-skill-cost": "audit-skill",
                "code-review-core": "ejryan89-code-review-core",
                "skill-core": "ejryan89-skill-core",
            },
            document["renamed"],
        )

    def test_skill_dependencies_are_recorded_from_manifest_version_8(self) -> None:
        self.assertEqual(8, manifest.SKILL_DEPS_VERSION)
        for version, upgraded in ((7, ["beta"]), (8, None)):
            with self.subTest(version=version):
                # Entries without hashes, which the upgrade never reads.
                data: Any = {
                    "manifest_version": version,
                    "sources": {"t/s": {"skills": {"alpha": {}, "beta": {}}}},
                }
                manifest._upgrade_dependencies(data)
                self.assertEqual(upgraded, data["sources"]["t/s"]["skills"]["alpha"].get("skill_deps"))

    def test_a_source_id_is_at_most_128_characters(self) -> None:
        self.assertEqual(128, source.SOURCE_ID_MAX_LENGTH)
